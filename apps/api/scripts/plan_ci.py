from __future__ import annotations

from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Any
from urllib import request


# Documents read by frontend tests still require the platform under L345.
PUBLIC_DOCUMENTS = frozenset(
    {"README.md", "spec.md", "architecture.md", "DESIGN.md", "AGENTS.md", "CLAUDE.md", "LICENSE"}
)
ARCHITECTURE_TOPIC = re.compile(r"architecture/[^/]+\.md")
SCORING_DOCS = "packages/aiw-scoring/docs/"
RELEASE_FILES = frozenset({"CHANGELOG.md", ".release-please-manifest.json"})
# Repository documents read by backend tests, rather than just mentioned in comments.
BACKEND_DOCUMENT_INPUTS = frozenset({
    "architecture/frontend-and-deployment.md",
    "deploy/aws/README.md",
    "deploy/aws/terraform/staging/README.md",
})
# Workflow configuration and external inputs read by frontend sources. Directory
# entries include recursive scans and template-generated fixture filenames.
FRONTEND_DISK_INPUTS = frozenset({
    ".github/workflows/api-ci.yml",
    ".github/scripts/",
    "AGENTS.md", "DESIGN.md", "README.md", "contracts/", "examples/",
    "apps/api/app/resources/deck_template.html",
    "apps/api/app/resources/output_html_rules.json",
    "apps/api/app/resources/output_templates/",
    "apps/api/app/core/deck_html.py",
    "apps/api/app/core/output_html.py",
    "apps/api/app/core/output_html_allowlist.py",
    "apps/api/app/core/output_html_declarations.py",
    "apps/api/app/core/output_html_elements.py",
    "apps/api/app/core/output_html_scope.py",
    "apps/api/app/core/output_html_styles.py",
    "apps/api/app/core/output_html_text.py",
    "apps/api/app/core/output_html_operations.py",
    "apps/api/app/core/source_html.py",
    "apps/api/app/content/output_html_rules.py",
    "apps/api/app/content/formats/refusals.py",
    "apps/api/app/content/deck_html_rules.py",
    "apps/api/app/core/deck_html_styles.py",
    "apps/api/app/core/deck_html_operations.py",
    "apps/api/app/services/feedback_assistant.py",
    "apps/api/fixtures/deck_v1/",
    "apps/api/fixtures/source_html_v1/head_prefix_cases.json",
    "apps/api/tests/fixtures/deck_validator_corpus.json",
    "apps/api/tests/fixtures/document_v1/",
    "apps/api/tests/fixtures/format_characterization/inputs/document_no_schema.json",
    "apps/api/tests/fixtures/output_validator_corpus.json",
})

TEST_ROOTS = ("apps/api/tests", "packages/aiw-scoring/tests")


def tenancy_required(paths: list[str], repository: Path) -> bool:
    """Skip only known independent inputs; unknown changes require the suite."""
    if not paths:
        return True
    test_changes = []
    for path in paths:
        if (Path(path).is_absolute() or ".." in path.split("/") or "\\" in path
                or any(ord(char) < 32 for char in path)):
            return True
        if path.startswith(tuple(root + "/" for root in TEST_ROOTS)):
            if (not path.endswith(".py") or not Path(path).stem.isascii() or "/fixtures/" in path
                    or Path(path).name in {"conftest.py", "__init__.py"}):
                return True
            test_changes.append(path)
        elif path in {"AGENTS.md", "CLAUDE.md"}:
            return True
        elif path.lower().endswith((".md", ".markdown")):
            continue
        elif (path.startswith(("apps/app/components/", "apps/app/__tests__/", "apps/app/tests/"))
              or (path.startswith("apps/app/") and path.endswith(".css"))):
            continue
        else:
            return True
    if not test_changes:
        return False
    suite = repository / "apps/api/tests_tenancy_postgres"
    pending = list(suite.rglob("*.py"))
    if not pending:
        return True
    modules: dict[str, set[Path]] = {}
    for root in TEST_ROOTS:
        for file in (repository / root).rglob("*.py"):
            modules.setdefault(file.stem, set()).add(file)
    # Include deleted files: an unchanged embedded import still depends on them.
    for path in test_changes:
        modules.setdefault(Path(path).stem, set()).add(repository / path)
    shared: set[Path] = set()
    try:
        while pending:
            file = pending.pop()
            # Token matching also covers imports inside subprocess Python strings.
            for name in set(re.findall(r"\b[A-Za-z_]\w*\b", file.read_text())) & modules.keys():
                for dependency in modules[name] - shared:
                    shared.add(dependency)
                    if dependency.is_file():
                        pending.append(dependency)
    except (OSError, UnicodeError) as exc:
        print(f"Tenancy input inventory unavailable ({type(exc).__name__}); full suite required")
        return True
    return any(repository / path in shared for path in test_changes)


def changed_paths(base: str, repository: Path) -> list[str]:
    if not isinstance(base, str) or re.fullmatch(r"[0-9a-f]{40}", base) is None:
        raise ValueError("CI planning requires a full pull-request base SHA")
    changed = subprocess.check_output(
        ["git", "diff", "--name-only", "--no-renames", "-z", base, "HEAD", "--"], cwd=repository,
    )
    return changed.decode("utf-8", errors="surrogateescape").split("\0")[:-1]


def tested_main_base(event: dict[str, Any], repository: Path) -> str:
    before = event["before"]
    if before == "0" * 40:
        raise ValueError("zero before SHA")
    if not isinstance(before, str) or re.fullmatch(r"[0-9a-f]{40}", before) is None:
        raise ValueError("invalid before SHA")
    if subprocess.run(["git", "merge-base", "--is-ancestor", before, "HEAD"], cwd=repository).returncode:
        raise ValueError("before SHA is not an ancestor of HEAD (force push)")
    ancestors = subprocess.check_output(
        ["git", "rev-list", "--topo-order", "HEAD"], cwd=repository, text=True,
    ).splitlines()[1:]
    green: set[str] = set()
    # Bound API work to five pages of 100 runs, with ten-second request timeouts.
    # GitHub lists the newest runs first, so the first page with a green ancestor has the nearest one. An older
    # green ancestor is also a sound base: the diff from it covers every change since a tested tree.
    for page in range(1, 6):
        url = (f"{os.environ.get('GITHUB_API_URL', 'https://api.github.com')}"
               f"/repos/{os.environ['GITHUB_REPOSITORY']}/actions/workflows/api-ci.yml/runs"
               f"?branch=main&event=push&status=success&per_page=100&page={page}")
        req = request.Request(url, headers={
            "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
            "Accept": "application/vnd.github+json",
        })
        try:
            with request.urlopen(req, timeout=10) as response:
                runs = json.load(response)["workflow_runs"]
            if not isinstance(runs, list) or any(not isinstance(run, dict) for run in runs):
                raise ValueError("invalid workflow runs")
            green.update(run["head_sha"] for run in runs
                         if run.get("event") == "push" and run.get("head_branch") == "main"
                         and run.get("status") == "completed" and run.get("conclusion") == "success")
        except (OSError, HTTPException, ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"run history unavailable ({type(exc).__name__})") from exc
        for ancestor in ancestors:
            if ancestor in green:
                return ancestor
        if len(runs) < 100:
            break
    scope = "bounded run history (500 runs)" if page == 5 and len(runs) == 100 else "run history"
    raise ValueError(f"no successful main push ancestor in {scope}")


def frontend_input(path: str) -> bool:
    return path.startswith("apps/app/") or any(
        path.startswith(watched) if watched.endswith("/") else path == watched
        for watched in FRONTEND_DISK_INPUTS
    )


def plan_tests(event_name: str, event: dict[str, Any], repository: Path) -> dict[str, Any]:
    main_push = event_name == "push" and event.get("ref") == "refs/heads/main"
    if event_name != "pull_request" and not main_push:
        return {"platform": True, "frontend_mode": "full", "tenancy": True, "reason": event_name}
    if main_push:
        try:
            base = tested_main_base(event, repository)
            paths = changed_paths(base, repository)
        except (KeyError, ValueError, OSError, subprocess.CalledProcessError) as exc:
            return {"platform": True, "frontend_mode": "full", "tenancy": True, "reason": f"main push base unproven: {exc}"}
    else:
        pr = event["pull_request"]
        base_ref = pr["base"].get("ref")
        if not isinstance(base_ref, str) or not base_ref:
            raise ValueError("CI planning requires a pull-request base ref")
        if any(label["name"] == "ci:full" for label in pr.get("labels", [])):
            return {"platform": True, "frontend_mode": "full", "tenancy": True, "reason": "ci:full label"}
        if base_ref != "main":
            return {"platform": False, "frontend_mode": "skip", "tenancy": False, "reason": "stack-internal PR"}
        base = pr["base"]["sha"]
        paths = changed_paths(base, repository)
    plan = plan_paths(paths, repository)
    if main_push:
        plan["reason"] += f"; main push base {base}"
        plan["base_sha"] = base
    return plan


def plan_paths(paths: list[str], repository: Path | None = None) -> dict[str, Any]:
    if not paths:
        return {"platform": True, "frontend_mode": "full", "tenancy": True, "reason": "empty PR diff"}
    if set(paths) <= RELEASE_FILES:
        return {"platform": False, "frontend_mode": "skip", "tenancy": False, "reason": "release metadata only"}
    tenancy = tenancy_required(paths, repository or Path(__file__).resolve().parents[3])
    frontend = any(frontend_input(path) for path in paths)
    if not tenancy and not frontend and not any(path in BACKEND_DOCUMENT_INPUTS for path in paths) and all(
        path in PUBLIC_DOCUMENTS or ARCHITECTURE_TOPIC.fullmatch(path)
        or (path.startswith(SCORING_DOCS) and not path.startswith(SCORING_DOCS + "library/"))
        for path in paths
    ):
        return {"platform": False, "frontend_mode": "skip", "tenancy": False, "reason": "public documentation only"}
    return {"platform": True, "frontend_mode": "full" if frontend else "skip",
            "tenancy": tenancy,
            "reason": "frontend source or disk input changed" if frontend else "no frontend inputs changed"}


def main() -> int:
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    plan = plan_tests(os.environ["GITHUB_EVENT_NAME"], event, Path.cwd())
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
        for name, value in plan.items():
            output.write(f"{name}={value if isinstance(value, str) else json.dumps(value)}\n")
    print(f"CI scope: {plan['reason']}")
    print(f"Backend: {'full suite, 8 shards' if plan['platform'] else 'skipped, 0 shards'}")
    print(f"Scoring: {'full suite, 2 shards' if plan['platform'] else 'skipped, 0 shards'}")
    print(f"Frontend: {'full suite, 3 shards' if plan['frontend_mode'] == 'full' else 'skipped, 0 shards'}")
    print(f"Tenancy: {'full suite, 3 shards' if plan['tenancy'] else 'skipped, inputs unchanged'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
