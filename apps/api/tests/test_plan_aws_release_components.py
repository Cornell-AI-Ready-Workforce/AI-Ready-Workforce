from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from scripts.plan_aws_release_components import (
    ReleasePlanError,
    build_release_plan,
)


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=check,
        capture_output=True,
        text=True,
    )


def _commit(repo: Path, message: str, changes: dict[str, str]) -> str:
    for relative, content in changes.items():
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


@pytest.fixture
def release_repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "release-test@example.com")
    _git(repo, "config", "user.name", "Release Test")
    deployed = _commit(repo, "deployed", {"baseline.txt": "deployed\n"})
    return repo, deployed


def _task_definition(
    path: Path,
    component: str,
    image_tag: str,
    git_sha: str,
    *,
    repository: str | None = None,
) -> Path:
    image_repository = repository or f"aiw-{component if component != 'worker' else 'api'}"
    path.write_text(
        json.dumps(
            {
                "taskDefinition": {
                    "containerDefinitions": [
                        {
                            "name": component,
                            "image": f"123456789012.dkr.ecr.us-east-1.amazonaws.com/{image_repository}:{image_tag}",
                            "environment": [
                                {"name": "AIW_GIT_SHA", "value": git_sha},
                            ],
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    return path


def _plan(
    tmp_path: Path,
    repo: Path,
    deployed_api: str,
    deployed_app: str,
    release_sha: str,
    *,
    force_full: bool = False,
) -> dict[str, object]:
    return build_release_plan(
        api_task_definition=_task_definition(
            tmp_path / "api.json", "api", deployed_api, deployed_api
        ),
        worker_task_definition=_task_definition(
            tmp_path / "worker.json", "worker", deployed_api, deployed_api
        ),
        app_task_definition=_task_definition(
            tmp_path / "app.json", "app", deployed_app, deployed_app
        ),
        release_sha=release_sha,
        repo_root=repo,
        force_full=force_full,
    )


def test_deployed_image_tag_must_be_a_commit_sha(
    tmp_path: Path,
    release_repo: tuple[Path, str],
) -> None:
    repo, deployed = release_repo

    with pytest.raises(ReleasePlanError, match="12- or 40-character commit SHA"):
        build_release_plan(
            api_task_definition=_task_definition(
                tmp_path / "api.json", "api", "main", deployed
            ),
            worker_task_definition=_task_definition(
                tmp_path / "worker.json", "worker", deployed, deployed
            ),
            app_task_definition=_task_definition(
                tmp_path / "app.json", "app", deployed, deployed
            ),
            release_sha=deployed,
            repo_root=repo,
        )


def test_deployed_image_must_use_the_component_repository(
    tmp_path: Path,
    release_repo: tuple[Path, str],
) -> None:
    repo, deployed = release_repo
    offending_image = (
        f"123456789012.dkr.ecr.us-east-1.amazonaws.com/foreign-api:{deployed}"
    )

    with pytest.raises(ReleasePlanError) as exc_info:
        build_release_plan(
            api_task_definition=_task_definition(
                tmp_path / "api.json",
                "api",
                deployed,
                deployed,
                repository="foreign-api",
            ),
            worker_task_definition=_task_definition(
                tmp_path / "worker.json", "worker", deployed, deployed
            ),
            app_task_definition=_task_definition(
                tmp_path / "app.json", "app", deployed, deployed
            ),
            release_sha=deployed,
            repo_root=repo,
        )

    assert "api" in str(exc_info.value)
    assert offending_image in str(exc_info.value)


def test_deployed_image_tag_must_match_aiw_git_sha(
    tmp_path: Path,
    release_repo: tuple[Path, str],
) -> None:
    repo, deployed = release_repo

    with pytest.raises(
        ReleasePlanError,
        match="captured api AIW_GIT_SHA does not match its image tag",
    ):
        build_release_plan(
            api_task_definition=_task_definition(
                tmp_path / "api.json", "api", deployed, "0" * 40
            ),
            worker_task_definition=_task_definition(
                tmp_path / "worker.json", "worker", deployed, deployed
            ),
            app_task_definition=_task_definition(
                tmp_path / "app.json", "app", deployed, deployed
            ),
            release_sha=deployed,
            repo_root=repo,
        )


@pytest.mark.parametrize(
    ("changed_path", "deploy_api_worker", "deploy_app", "roll_app_after_api"),
    (
        ("apps/api/app/example.py", True, False, False),
        ("apps/api/tests/test_example.py", False, False, False),
        ("apps/api/tests/fixtures/input.json", False, False, False),
        ("apps/api/tests/fixtures/document_v1/example.json", True, False, False),
        ("apps/api/tests_tenancy_postgres/test_example.py", False, False, False),
        ("apps/api/tests_support/runtime.py", True, False, False),
        ("packages/aiw-scoring/src/aiw_scoring/rubric.py", True, False, False),
        ("packages/aiw-scoring/docs/judged-item-format.md", False, False, False),
        ("deploy/aws/release_checks.sh", False, False, False),
        ("deploy/aws/capacity.json", False, False, False),
        ("deploy/aws/one-shots/example.sql", True, False, False),
        ("deploy/aws/one-shots/score-promotions.sql", True, False, False),
        ("deploy/aws/one-shots/README.md", True, False, False),
        ("deploy/aws/release_ship.sh", False, False, False),
        ("deploy/aws/release_manual_stages.sh", False, False, False),
        ("deploy/aws/release_gate_timeout.py", False, False, False),
        ("apps/app/app/page.tsx", False, True, False),
        ("apps/app/__tests__/example.ts", False, False, False),
        ("apps/app/lib/__tests__/example.ts", False, False, False),
        ("apps/app/lib/example.test.ts", False, False, False),
        ("apps/app/components/example.test.tsx", False, False, False),
        ("apps/app/example.e2e.ts", False, False, False),
        ("apps/app/tests/support/example.ts", False, False, False),
        ("apps/app/lib/tests/runtime.ts", False, True, False),
        ("apps/app/lib/example.test-helper.ts", False, True, False),
        ("apps/api/scripts/render_aws_deploy_templates.py", True, True, False),
        ("apps/api/scripts/aws_deploy_env_file.py", True, True, False),
        ("apps/api/scripts/aws_deploy_url_checks.py", True, True, False),
        ("contracts/api/openapi.yaml", True, True, True),
        ("contracts/api/CHANGELOG.md", False, False, True),
        ("apps/app/lib/aiw/api-schema.d.ts", False, True, True),
    ),
)
def test_classifies_component_and_inert_paths(
    tmp_path: Path,
    release_repo: tuple[Path, str],
    changed_path: str,
    deploy_api_worker: bool,
    deploy_app: bool,
    roll_app_after_api: bool,
) -> None:
    repo, deployed = release_repo
    release_sha = _commit(repo, "release", {changed_path: "changed\n"})

    plan = _plan(tmp_path, repo, deployed, deployed, release_sha)

    assert plan["deploy_api_worker"] is deploy_api_worker
    assert plan["deploy_app"] is deploy_app
    assert plan["roll_app_after_api"] is roll_app_after_api
    assert plan["deployed_api_sha"] == deployed
    assert plan["deployed_app_sha"] == deployed
    assert isinstance(plan["reasons"], list)
    assert any("roll_app_after_api=" in reason for reason in plan["reasons"])


@pytest.mark.parametrize(
    ("runtime_path", "deploy_api_worker", "deploy_app"),
    (
        ("apps/api/app/example.py", True, False),
        ("apps/app/app/page.tsx", False, True),
        ("apps/api/alembic/versions/example.py", True, True),
        ("apps/api/app/models/example.py", True, True),
        ("deploy/aws/one-shots/example.sql", True, True),
    ),
)
def test_test_only_changes_preserve_mixed_runtime_migration_and_one_shot_selection(
    tmp_path: Path,
    release_repo: tuple[Path, str],
    runtime_path: str,
    deploy_api_worker: bool,
    deploy_app: bool,
) -> None:
    repo, deployed = release_repo
    release_sha = _commit(repo, "release", {
        "apps/api/tests/test_example.py": "changed\n",
        "apps/api/tests_tenancy_postgres/test_example.py": "changed\n",
        "apps/app/__tests__/example.test.ts": "changed\n",
        runtime_path: "changed\n",
    })

    plan = _plan(tmp_path, repo, deployed, deployed, release_sha)

    assert plan["deploy_api_worker"] is deploy_api_worker
    assert plan["deploy_app"] is deploy_app
    assert plan["roll_app_after_api"] is False


def test_release_metadata_only_skips_both_components(
    tmp_path: Path,
    release_repo: tuple[Path, str],
) -> None:
    repo, deployed = release_repo
    release_sha = _commit(
        repo,
        "release",
        {
            ".release-please-manifest.json": '{".": "0.1.3"}\n',
            "CHANGELOG.md": "# 0.1.3\n",
        },
    )

    plan = _plan(tmp_path, repo, deployed, deployed, release_sha)

    assert plan["deploy_api_worker"] is False
    assert plan["deploy_app"] is False
    assert isinstance(plan["reasons"], list)
    assert "API/worker inputs unchanged; skipping API/worker deploy" in plan["reasons"]
    assert "app inputs unchanged; skipping app deploy" in plan["reasons"]


def test_unknown_path_selects_both_components_fail_safe(
    tmp_path: Path,
    release_repo: tuple[Path, str],
) -> None:
    repo, deployed = release_repo
    release_sha = _commit(repo, "release", {"deploy/tooling/config.toml": "changed\n"})

    plan = _plan(tmp_path, repo, deployed, deployed, release_sha)

    assert plan["deploy_api_worker"] is True
    assert plan["deploy_app"] is True
    assert plan["roll_app_after_api"] is True
    assert isinstance(plan["reasons"], list)
    assert any("unclassified" in reason for reason in plan["reasons"])


def test_each_component_diff_uses_its_own_deployed_commit(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "release-test@example.com")
    _git(repo, "config", "user.name", "Release Test")
    deployed_api = _commit(repo, "api deployed", {"baseline.txt": "deployed\n"})
    deployed_app = _commit(repo, "app deployed", {"apps/app/lib/aiw/api-schema.d.ts": "current\n"})
    release_sha = _commit(repo, "api release", {"apps/api/app/example.py": "changed\n"})

    plan = _plan(tmp_path, repo, deployed_api, deployed_app, release_sha)

    assert plan["deploy_api_worker"] is True
    assert plan["deploy_app"] is False
    assert plan["roll_app_after_api"] is True

    plan = _plan(tmp_path, repo, deployed_app, deployed_api, release_sha)
    assert plan["deploy_app"] is True
    assert plan["roll_app_after_api"] is False


def test_force_full_selects_both_components(
    tmp_path: Path,
    release_repo: tuple[Path, str],
) -> None:
    repo, deployed = release_repo
    release_sha = _commit(repo, "docs", {"docs/release.md": "changed\n"})

    plan = _plan(
        tmp_path,
        repo,
        deployed,
        deployed,
        release_sha,
        force_full=True,
    )

    assert plan["deploy_api_worker"] is True
    assert plan["deploy_app"] is True
    assert plan["roll_app_after_api"] is False
    assert isinstance(plan["reasons"], list)
    assert any("force-full" in reason for reason in plan["reasons"])


@pytest.mark.parametrize("force_full", (False, True))
def test_service_definition_changes_are_a_hard_error_even_when_forced(
    tmp_path: Path,
    release_repo: tuple[Path, str],
    force_full: bool,
) -> None:
    repo, deployed = release_repo
    changed = "deploy/aws/ecs/service-definitions/api-service.json"
    release_sha = _commit(repo, "service definition", {changed: "{}\n"})

    with pytest.raises(
        ReleasePlanError,
        match="apply them out-of-band first",
    ) as exc_info:
        _plan(
            tmp_path,
            repo,
            deployed,
            deployed,
            release_sha,
            force_full=force_full,
        )

    assert changed in str(exc_info.value)


@pytest.mark.parametrize(
    ("worker_tag", "worker_git_sha", "message"),
    (
        ("0" * 40, "0" * 40, "image tags differ"),
        (None, "0" * 40, "captured worker AIW_GIT_SHA does not match"),
    ),
)
def test_api_worker_release_identity_must_match(
    tmp_path: Path,
    release_repo: tuple[Path, str],
    worker_tag: str | None,
    worker_git_sha: str | None,
    message: str,
) -> None:
    repo, deployed = release_repo
    release_sha = _commit(repo, "release", {"docs/release.md": "changed\n"})
    api = _task_definition(tmp_path / "api.json", "api", deployed, deployed)
    worker = _task_definition(
        tmp_path / "worker.json",
        "worker",
        worker_tag or deployed,
        worker_git_sha or deployed,
    )
    app = _task_definition(tmp_path / "app.json", "app", deployed, deployed)

    with pytest.raises(ReleasePlanError, match=message):
        build_release_plan(
            api_task_definition=api,
            worker_task_definition=worker,
            app_task_definition=app,
            release_sha=release_sha,
            repo_root=repo,
            force_full=False,
        )


def test_deployed_commit_must_be_an_ancestor_of_release(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "release-test@example.com")
    _git(repo, "config", "user.name", "Release Test")
    root = _commit(repo, "root", {"baseline.txt": "root\n"})
    release_sha = _commit(repo, "release", {"docs/release.md": "release\n"})
    _git(repo, "checkout", "-b", "diverged", root)
    deployed = _commit(repo, "diverged", {"baseline.txt": "diverged\n"})

    with pytest.raises(ReleasePlanError, match="not an ancestor"):
        _plan(tmp_path, repo, deployed, deployed, release_sha)


@pytest.mark.parametrize(
    ("live", "requested", "rolls"),
    [
        ("true", None, True), ("true", "false", True), ("true", "true", False),
        ("false", "true", True), (None, "true", True), (None, "", False),
    ],
)
def test_a_sign_on_change_rolls_the_api_without_a_source_change(
    tmp_path, release_repo, monkeypatch, live, requested, rolls,
):
    repo, deployed = release_repo
    release_sha = _commit(repo, "app only", {"apps/app/page.tsx": "page\n"})
    monkeypatch.delenv("AIW_SSO_ENABLED", raising=False)
    if requested is not None:
        monkeypatch.setenv("AIW_SSO_ENABLED", requested)
    api = _task_definition(tmp_path / "live.json", "api", deployed, deployed)
    if live is not None:
        document = json.loads(api.read_text())
        document["taskDefinition"]["containerDefinitions"][0]["environment"].append(
            {"name": "AIW_SSO_ENABLED", "value": live}
        )
        api.write_text(json.dumps(document))

    plan = build_release_plan(
        api_task_definition=api,
        worker_task_definition=_task_definition(tmp_path / "worker.json", "worker", deployed, deployed),
        app_task_definition=_task_definition(tmp_path / "app.json", "app", deployed, deployed),
        release_sha=release_sha,
        repo_root=repo,
    )

    assert (plan["deploy_api_worker"], plan["deploy_app"]) == (rolls, True)
    assert any("AIW_SSO_ENABLED" in reason for reason in plan["reasons"]) is rolls
