#!/usr/bin/env python
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[3]
# The staging workflow runs this file with bare Python.
if str(ROOT_DIR / "apps" / "api") not in sys.path:
    sys.path.insert(0, str(ROOT_DIR / "apps" / "api"))

from scripts.aws_deploy_env_file import AwsServiceReleaseEnvError, requested_sign_on

SHARED_RELEASE_SCRIPTS = frozenset(
    {
        "apps/api/scripts/aws_deploy_env_file.py",
        "apps/api/scripts/aws_deploy_url_checks.py",
        "apps/api/scripts/derive_aws_service_release_env.py",
        "apps/api/scripts/render_aws_deploy_templates.py",
    }
)


class ReleasePlanError(RuntimeError):
    pass


def _read_task_definition(path: Path, component: str) -> tuple[str, str]:
    try:
        payload: Any = json.loads(path.read_text(encoding="utf-8"))
        task_definition = payload["taskDefinition"]
        containers = [
            item
            for item in task_definition["containerDefinitions"]
            if item.get("name") == component
        ]
    except (FileNotFoundError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise ReleasePlanError(
            f"unable to read captured {component} task definition: {path}"
        ) from exc
    if len(containers) != 1:
        raise ReleasePlanError(
            f"captured {component} task definition must contain one {component} container"
        )

    image = containers[0].get("image")
    if not isinstance(image, str) or not image.strip() or "@" in image:
        raise ReleasePlanError(
            f"captured {component} task definition has an invalid image reference"
        )
    last_segment = image.rsplit("/", maxsplit=1)[-1]
    if ":" not in last_segment:
        raise ReleasePlanError(
            f"captured {component} image must use an immutable tag"
        )
    image_tag = last_segment.rsplit(":", maxsplit=1)[1].strip()
    if not image_tag:
        raise ReleasePlanError(
            f"captured {component} image must use an immutable tag"
        )
    if re.fullmatch(r"[0-9a-f]{12}|[0-9a-f]{40}", image_tag) is None:
        raise ReleasePlanError(
            f"captured {component} image tag must be a 12- or 40-character commit SHA"
        )
    repository = last_segment.split(":", maxsplit=1)[0]
    expected_repository = {
        "api": "aiw-api",
        "worker": "aiw-api",
        "app": "aiw-app",
    }[component]
    if repository != expected_repository:
        raise ReleasePlanError(
            f"captured {component} task definition has an unexpected image: {image}"
        )

    environment = containers[0].get("environment", [])
    git_sha_values = [
        item.get("value")
        for item in environment
        if item.get("name") == "AIW_GIT_SHA"
    ]
    if (
        len(git_sha_values) != 1
        or not isinstance(git_sha_values[0], str)
        or not git_sha_values[0].strip()
    ):
        raise ReleasePlanError(
            f"captured {component} task definition must contain one AIW_GIT_SHA value"
        )
    git_sha = git_sha_values[0].strip()
    if git_sha != image_tag:
        raise ReleasePlanError(
            f"captured {component} AIW_GIT_SHA does not match its image tag"
        )
    return image_tag, git_sha


def _sign_on_change(api_task_definition: Path) -> str | None:
    payload = json.loads(api_task_definition.read_text(encoding="utf-8"))
    container = next(
        item for item in payload["taskDefinition"]["containerDefinitions"] if item.get("name") == "api"
    )
    live = next(
        (item.get("value") for item in container["environment"] if item.get("name") == "AIW_SSO_ENABLED"),
        "false",
    )
    try:
        requested = requested_sign_on()
    except AwsServiceReleaseEnvError as exc:
        raise ReleasePlanError(str(exc)) from exc
    return None if requested == live else f"AIW_SSO_ENABLED changes from {live} to {requested}"


def _git(repo_root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "git command failed"
        raise ReleasePlanError(detail)
    return result.stdout.strip()


def _resolve_commit(repo_root: Path, revision: str, label: str) -> str:
    try:
        return _git(repo_root, "rev-parse", "--verify", f"{revision}^{{commit}}")
    except ReleasePlanError as exc:
        raise ReleasePlanError(
            f"unable to resolve deployed {label} image tag {revision!r} to a commit"
        ) from exc


def _require_ancestor(
    repo_root: Path,
    deployed_commit: str,
    release_commit: str,
    label: str,
) -> None:
    result = subprocess.run(
        [
            "git",
            "-C",
            str(repo_root),
            "merge-base",
            "--is-ancestor",
            deployed_commit,
            release_commit,
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode == 1:
        raise ReleasePlanError(
            f"deployed {label} commit {deployed_commit} is not an ancestor of "
            f"release {release_commit}"
        )
    if result.returncode != 0:
        detail = result.stderr.strip() or "git merge-base failed"
        raise ReleasePlanError(
            f"unable to verify deployed {label} ancestry: {detail}"
        )


def _changed_paths(repo_root: Path, deployed: str, release: str) -> set[str]:
    output = _git(repo_root, "diff", "--name-only", f"{deployed}..{release}")
    return {line for line in output.splitlines() if line}


def is_test_only(path: str) -> bool:
    # seed_scale.py ships in the API image and reads these fixture sizes.
    resource = "apps/api/tests/fixtures/document_v1"
    if path == resource or path.startswith(resource + "/"):
        return False
    if path.startswith(("apps/api/tests/", "apps/api/tests_tenancy_postgres/")):
        return True
    return path.startswith("apps/app/") and (
        path.startswith("apps/app/tests/")
        or "__tests__" in Path(path).parts
        or path.endswith((".test.ts", ".test.tsx", ".e2e.ts"))
    )


def _matches_api_worker(path: str) -> bool:
    return (
        path in {"pyproject.toml", "uv.lock", "README.md"}
        or path.startswith("apps/api/")
        or path.startswith("deploy/aws/one-shots/")
        or (
            path.startswith("packages/aiw-scoring/")
            and not path.startswith("packages/aiw-scoring/docs/")
        )
        or path.startswith("examples/assessments/mint-manifests/")
        or path
        in {
            "deploy/aws/ecs/task-definitions/api.json",
            "deploy/aws/ecs/task-definitions/worker.json",
        }
        or path in SHARED_RELEASE_SCRIPTS
    )


def _matches_app(path: str) -> bool:
    return (
        path.startswith("apps/app/")
        or path == "deploy/aws/ecs/task-definitions/app.json"
        or path in SHARED_RELEASE_SCRIPTS
    )


def _is_inert(path: str) -> bool:
    return (
        is_test_only(path)
        or path.startswith("docs/")
        or path.startswith("packages/aiw-scoring/docs/")
        or path.startswith("output/")
        or path.startswith(".github/")
        or path.startswith("memory/")
        or path.startswith("memories/")
        or path.startswith("plans/")
        or path.startswith(".codex/")
        or path.startswith(".agents/")
        or path.endswith(".md")
        or path
        in {
            ".release-please-manifest.json",
            "release-please-config.json",
            "deploy/aws/capacity.json",
            "deploy/aws/release_checks.sh",
            "deploy/aws/release_fast_lane.sh",
            "deploy/aws/release_ship.sh",
            "deploy/aws/release_manual_stages.sh",
            "deploy/aws/release_gate_timeout.py",
            "deploy/aws/wait_for_rollout.sh",
        }
    )


def _summarize_paths(paths: set[str]) -> str:
    return ", ".join(sorted(paths))


def build_release_plan(
    *,
    api_task_definition: Path,
    worker_task_definition: Path,
    app_task_definition: Path,
    release_sha: str,
    repo_root: Path = ROOT_DIR,
    force_full: bool = False,
) -> dict[str, object]:
    api_tag, api_git_sha = _read_task_definition(api_task_definition, "api")
    worker_tag, worker_git_sha = _read_task_definition(
        worker_task_definition, "worker"
    )
    app_tag, _app_git_sha = _read_task_definition(app_task_definition, "app")
    if api_tag != worker_tag:
        raise ReleasePlanError(
            f"deployed API and worker image tags differ: api={api_tag} worker={worker_tag}"
        )
    if api_git_sha != worker_git_sha:
        raise ReleasePlanError(
            "deployed API and worker AIW_GIT_SHA values differ: "
            f"api={api_git_sha} worker={worker_git_sha}"
        )

    release_commit = _resolve_commit(repo_root, release_sha, "release")
    deployed_api_commit = _resolve_commit(repo_root, api_tag, "API/worker")
    deployed_app_commit = _resolve_commit(repo_root, app_tag, "app")
    _require_ancestor(
        repo_root,
        deployed_api_commit,
        release_commit,
        "API/worker",
    )
    _require_ancestor(
        repo_root,
        deployed_app_commit,
        release_commit,
        "app",
    )

    api_paths = _changed_paths(repo_root, deployed_api_commit, release_commit)
    app_paths = _changed_paths(repo_root, deployed_app_commit, release_commit)
    all_paths = api_paths | app_paths
    service_definition_paths = {
        path
        for path in all_paths
        if path.startswith("deploy/aws/ecs/service-definitions/")
    }
    if service_definition_paths:
        raise ReleasePlanError(
            "service-definition changes cannot be applied by this workflow; "
            "apply them out-of-band first: "
            f"{_summarize_paths(service_definition_paths)}"
        )

    include_tests = any(path.startswith((
        "deploy/aws/one-shots/", "apps/api/alembic/", "apps/api/app/models/",
    )) for path in all_paths)
    api_inputs = {
        path for path in api_paths
        if _matches_api_worker(path) and (include_tests or not is_test_only(path))
    }
    app_inputs = {
        path for path in app_paths
        if _matches_app(path) and (include_tests or not is_test_only(path))
    }
    unclassified = {
        path
        for path in all_paths
        if not _matches_api_worker(path)
        and not _matches_app(path)
        and not _is_inert(path)
    }
    contract_paths = {
        path
        for path in api_paths
        if path.startswith("contracts/api/")
        or path == "apps/app/lib/aiw/api-schema.d.ts"
    }
    roll_app_after_api = bool(contract_paths or unclassified)
    sign_on_change = _sign_on_change(api_task_definition)

    reasons: list[str] = []
    if force_full:
        deploy_api_worker = True
        deploy_app = True
        reasons.append("force-full requested; selecting API/worker and app")
    elif unclassified:
        deploy_api_worker = True
        deploy_app = True
        reasons.append(
            "unclassified paths require a fail-safe full deploy: "
            f"{_summarize_paths(unclassified)}"
        )
    else:
        deploy_api_worker = bool(api_inputs or sign_on_change)
        deploy_app = bool(app_inputs)

    if api_inputs:
        reason = "API/worker inputs changed"
        if any(path.startswith("deploy/aws/one-shots/") for path in api_inputs):
            reason += " (one-shot image must be published and scanned)"
        reasons.append(f"{reason}: {_summarize_paths(api_inputs)}")
    if sign_on_change:
        reasons.append(sign_on_change)
    if app_inputs:
        reasons.append(f"app inputs changed: {_summarize_paths(app_inputs)}")
    if not deploy_api_worker:
        reasons.append("API/worker inputs unchanged; skipping API/worker deploy")
    if not deploy_app:
        reasons.append("app inputs unchanged; skipping app deploy")
    if not all_paths:
        reasons.append("release matches both deployed component commits")
    if contract_paths:
        reasons.append(
            "roll_app_after_api=true: API contract changed: "
            f"{_summarize_paths(contract_paths)}"
        )
    elif unclassified:
        reasons.append("roll_app_after_api=true: fail-safe full deploy")
    else:
        reasons.append(
            "roll_app_after_api=false: API contract unchanged; app may roll with API/worker"
        )

    return {
        "deploy_api_worker": deploy_api_worker,
        "deploy_app": deploy_app,
        "roll_app_after_api": roll_app_after_api,
        "deployed_api_sha": deployed_api_commit,
        "deployed_app_sha": deployed_app_commit,
        "reasons": reasons,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Select AWS service components required for a release."
    )
    parser.add_argument("--api-task-definition", type=Path, required=True)
    parser.add_argument("--worker-task-definition", type=Path, required=True)
    parser.add_argument("--app-task-definition", type=Path, required=True)
    parser.add_argument("--release-sha", required=True)
    parser.add_argument("--repo-root", type=Path, default=ROOT_DIR)
    parser.add_argument("--force-full", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        plan = build_release_plan(
            api_task_definition=args.api_task_definition,
            worker_task_definition=args.worker_task_definition,
            app_task_definition=args.app_task_definition,
            release_sha=args.release_sha,
            repo_root=args.repo_root,
            force_full=args.force_full,
        )
    except ReleasePlanError as exc:
        print(f"release component planning failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(plan, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
