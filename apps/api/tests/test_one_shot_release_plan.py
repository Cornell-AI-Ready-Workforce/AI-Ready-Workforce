from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from test_plan_aws_release_components import (
    _commit,
    _plan,
    _task_definition,
    release_repo as release_repo,
)

ROOT = Path(__file__).resolve().parents[3]
ONE_SHOT = "deploy/aws/one-shots/example.sql"

from tests.recovery_day_sql_scope import one_shot_test_path


def _fast_lane_plan(tmp_path: Path, repo: Path, deployed: str, release: str) -> dict[str, object]:
    # Copy after the release commit so harness files cannot select a service.
    for relative in (
        "deploy/aws/release_fast_lane.sh",
        "deploy/aws/release_checks.sh",
        "deploy/aws/wait_for_rollout.sh",
        "apps/api/scripts/plan_aws_release_components.py",
        "apps/api/scripts/aws_deploy_env_file.py",
    ):
        target = repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)
    work = tmp_path / "work"
    tasks = work / "rendered/ecs/task-definitions"
    tasks.mkdir(parents=True)
    (tasks / "api.json").write_text(json.dumps({"containerDefinitions": [
        {"name": "api", "environment": [{"name": "AIW_SSO_ENABLED", "value": "false"}]},
    ]}))
    (work / "rendered/.complete").touch()
    for component in ("api", "worker", "app"):
        _task_definition(work / f"prior-{component}-task-definition.json", component, deployed, deployed)
    unexpected = tmp_path / "unexpected-calls"
    bash_env = tmp_path / "bash-env"
    bash_env.write_text(r'''
unexpected() { printf '%s\n' "$*" >>"$UNEXPECTED_CALLS"; return 99; }
authmux() { unexpected authmux "$@"; }
docker() { unexpected docker "$@"; }
curl() { unexpected curl "$@"; }
gh() { unexpected gh "$@"; }
uv() { unexpected uv "$@"; }
python() { "$TEST_PYTHON" "$@"; }
''')
    (repo / "deploy/aws/.env").write_text("AIW_AWS_ACCOUNT_ID=123456789012\n")
    result = subprocess.run(
        ["bash", str(repo / "deploy/aws/release_fast_lane.sh"), "plan", release],
        cwd=repo,
        env={
            **os.environ, "BASH_ENV": str(bash_env), "TEST_PYTHON": sys.executable,
            "UNEXPECTED_CALLS": str(unexpected), "AIW_FAST_LANE_CAFFEINATED": "1", "AIW_FAST_LANE_ENV_FILE": "",
            "AIW_FAST_LANE_PLAN_ONLY": "1", "AIW_FAST_LANE_WORK": str(work),
        },
        capture_output=True, text=True, timeout=10,
    )
    assert not unexpected.exists(), unexpected.read_text() if unexpected.exists() else ""
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads((work / "plan.json").read_text())


@pytest.mark.parametrize("entrypoint", ("planner", "fast-lane"))
@pytest.mark.parametrize(("extra_paths", "deploy_app", "after_api"), (
    pytest.param((), False, False, id="one-shot-only"),
    pytest.param(("docs/release.md",), False, False, id="one-shot-and-docs"),
    pytest.param(("apps/app/app/page.tsx",), True, False, id="one-shot-and-app"),
    pytest.param(("apps/app/lib/aiw/api-schema.d.ts",), True, True, id="one-shot-and-app-contract"),
    pytest.param(("apps/api/tests/test_example.py",), False, False, id="one-shot-and-api-tests"),
    pytest.param(("apps/app/__tests__/example.test.ts",), True, False, id="one-shot-and-app-tests"),
))
def test_one_shot_release_selects_api_image_and_preserves_app_ordering(
    tmp_path: Path,
    release_repo: tuple[Path, str],
    entrypoint: str,
    extra_paths: tuple[str, ...],
    deploy_app: bool,
    after_api: bool,
) -> None:
    repo, deployed = release_repo
    release = _commit(repo, "one-shot release", dict.fromkeys((ONE_SHOT, *extra_paths), "changed\n"))
    plan = (
        _plan(tmp_path, repo, deployed, deployed, release) if entrypoint == "planner"
        else _fast_lane_plan(tmp_path, repo, deployed, release)
    )

    assert plan["deploy_api_worker"] is True
    assert plan["deploy_app"] is deploy_app
    assert plan["roll_app_after_api"] is after_api
    assert isinstance(plan["reasons"], list)
    assert any("one-shot" in reason and "image" in reason and ONE_SHOT in reason for reason in plan["reasons"])
    if entrypoint == "fast-lane":
        assert (tmp_path / "work/plan.tsv").read_text() == (
            f"aiw-dedicated-api\troll\t{deployed}\n"
            f"aiw-dedicated-worker\troll\t{deployed}\n"
            f"aiw-dedicated-app\t{'roll' if deploy_app else 'skip'}\t{deployed}\n"
        )


@pytest.mark.parametrize("filename", (
    "latency-census-read.sql", "scoring-latency-census-read.sql", "score-promotions.sql",
    "recovery-day-unit-v3.sql", "edit-failure-census-read.sql", "assistant-cache-census-read.sql",
    "unit-pin-census-read.sql", "job-session-census-read.sql", "job-attempt-index-number.sql",
    "job-attempt-duplicates-read.sql",
    "job-attempt-duplicates-repair.sql",
    "score-result-unique.sql", "score-result-unique-reverse.sql",
))
def test_one_shots_are_included_in_the_api_image(tmp_path, release_repo, filename):
    repo, deployed = release_repo
    path = "deploy/aws/one-shots/" + filename
    release = _commit(repo, "one-shot", {path: one_shot_test_path(filename).read_text()})
    plan = _plan(tmp_path, repo, deployed, deployed, release)
    assert plan["deploy_api_worker"] is True
    assert plan["deploy_app"] is False
    assert any("one-shot" in reason and "image" in reason and path in reason for reason in plan["reasons"])
