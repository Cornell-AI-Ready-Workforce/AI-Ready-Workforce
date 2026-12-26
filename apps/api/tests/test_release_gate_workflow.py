from pathlib import Path
import re

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize(
    ("api_status", "secret_status", "passes"),
    [("success", "success", True), ("failure", "success", False),
     ("success", "cancelled", False), ("pending", "success", False),
     ("success", "missing", False)],
)
def test_fast_lane_gate_requires_both_successful_push_runs(
    tmp_path, api_status, secret_status, passes
):
    import json
    import os
    import subprocess

    source = (ROOT / "deploy/aws/release_fast_lane.sh").read_text()
    script = source.split("\ngate)\n", 1)[1].split("\nbuild)\n", 1)[0].removesuffix(";;")
    gate_sha = "b" * 40
    for name, status in (("api-ci", api_status), ("secret-scan", secret_status)):
        runs = [] if status == "missing" else [{
            "status": "in_progress" if status == "pending" else "completed",
            "conclusion": None if status == "pending" else status,
        }]
        (tmp_path / f"{name}.yml.json").write_text(json.dumps(runs))
    result = subprocess.run(
        ["bash", "-c", r'''
set -euo pipefail
uv() {
  [[ "$*" == "run python apps/api/scripts/release_gate_sha.py --release-sha $SHA" ]] || return 90
  printf '{"gate_sha":"%s","reason":"metadata merge"}\n' "$TEST_GATE_SHA"
}
gh() {
  printf '%s\n' "$*" >>"$FIXTURES/gh.log"
  [[ "$1 $2 $3 $4 $5" == "run list --commit $TEST_GATE_SHA --workflow" ]] || return 91
  [[ "$7 $8 $9 ${10}" == "--event push --json conclusion,status" ]] || return 92
  cat "$FIXTURES/$6.json"
}
''' + script],
        env={**os.environ, "SHA": "a" * 40, "TEST_GATE_SHA": gate_sha,
             "FIXTURES": str(tmp_path)},
        capture_output=True, text=True, timeout=5,
    )
    assert (result.returncode == 0) is passes, result.stderr
    assert f"gate sha {gate_sha} (metadata merge)" in result.stdout
    calls = (tmp_path / "gh.log").read_text().splitlines()
    assert len(calls) == 2
    assert "api-ci.yml" in calls[0] and "secret-scan.yml" in calls[1]
    assert "gate OK" in result.stdout if passes else "both workflows need" in result.stderr


def test_api_ci_workflow_has_strict_release_gates():
    workflow_path = ROOT / ".github" / "workflows" / "api-ci.yml"
    content = workflow_path.read_text(encoding="utf-8")

    assert "check_contract_governance.py" in content
    assert "check_openapi_sync.py" in content
    assert "check_frontend_contract_sync.py" in content
    assert "check_score_drift.py" in content
    assert "check_memory_eval.py" in content
    assert "staging_smoke.py" in content
    assert "load_pilot.py" in content
    assert "check_api_examples.py" in content
    assert "check_export_schema.py" in content
    assert "check_report_summary_consistency.py" in content
    assert "guard_postgres_migration_target.py" in content
    assert "check_migration_head.py" in content
    assert "alembic" in content
    assert "postgres" in content
    assert "staging-smoke.log" in content
    assert "load-pilot.log" in content


def test_release_gate_provisions_router_configs_before_startup():
    api_ci = yaml.safe_load((ROOT / ".github" / "workflows" / "api-ci.yml").read_text(encoding="utf-8"))
    steps = api_ci["jobs"]["release-smoke"]["steps"]
    named_steps = {step["name"]: (index, step) for index, step in enumerate(steps) if "name" in step}

    migration_index = named_steps["Postgres migration gate"][0]
    bootstrap_index, bootstrap_step = named_steps["Provision release-gate tenants"]
    startup_index = named_steps["Start API and worker"][0]

    assert migration_index < bootstrap_index < startup_index
    assert bootstrap_step["run"].strip() == "uv run python apps/api/scripts/bootstrap_release_gate_tenants.py"


def test_github_workflow_actions_are_pinned_and_node_version_is_explicit():
    api_ci = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "api-ci.yml").read_text(encoding="utf-8")
    )
    samples_a11y = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "samples-a11y.yml").read_text(encoding="utf-8")
    )

    release_gate_steps = api_ci["jobs"]["release-smoke"]["steps"]
    assert re.fullmatch(r"actions/upload-artifact@[0-9a-f]{40}", release_gate_steps[-1]["uses"])

    axe_steps = samples_a11y["jobs"]["axe"]["steps"]
    assert re.fullmatch(r"actions/checkout@[0-9a-f]{40}", axe_steps[0]["uses"])
    assert re.fullmatch(r"actions/setup-node@[0-9a-f]{40}", axe_steps[1]["uses"])
    assert axe_steps[1]["with"]["node-version"] == "26.15.0"


def test_api_ci_test_job_pins_database_url_for_contract_scripts():
    """The post-pytest contract scripts import app.main outside pytest; with the
    SQLite default gone they need an explicit AIW_DATABASE_URL in the job env."""
    api_ci = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "api-ci.yml").read_text(encoding="utf-8")
    )
    assert (
        api_ci["jobs"]["backend-checks"]["env"]["AIW_DATABASE_URL"]
        == "sqlite+pysqlite:///:memory:"
    )


def test_api_ci_test_job_runs_the_suite_on_postgres():
    """The backend suite runs on Postgres (slice F): the test job must stand up a
    Postgres container and hand conftest an admin URL to create its ephemeral
    per-worker databases, with strict-mode set so an unreachable DB fails the
    gate rather than skipping the whole suite into a false green."""
    api_ci = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "api-ci.yml").read_text(encoding="utf-8")
    )
    test_job = api_ci["jobs"]["backend-tests"]
    startup = next(step for step in test_job["steps"] if step.get("name") == "Start Postgres")
    assert startup == {"name": "Start Postgres", "uses": "./.github/actions/start-postgres",
                       "with": {"database": "aiw_test"}}
    assert (
        test_job["env"]["AIW_TEST_ADMIN_URL"]
        == "postgresql+psycopg://aiw:aiw@127.0.0.1:5432/aiw_test"
    )
    assert test_job["env"]["AIW_TEST_REQUIRE_DB"] == "1"


def test_ci_postgres_health_wait_fails_closed(tmp_path):
    import os
    import subprocess

    workflow = yaml.safe_load((ROOT / ".github/workflows/api-ci.yml").read_text())
    script = (ROOT / ".github/scripts/start-postgres.sh").read_text()
    assert "public.ecr.aws/docker/library/postgres:" in script
    docker = tmp_path / "docker"
    docker.write_text('''#!/bin/sh
printf '%s\\n' "$*" >> "$DOCKER_LOG"
case "$1" in
  pull)
    count=$(cat "$PULL_COUNT" 2>/dev/null || echo 0)
    count=$((count + 1))
    echo "$count" > "$PULL_COUNT"
    if [ "$count" -le "$PULL_FAILURES" ]; then
      echo 'docker: toomanyrequests: Rate exceeded' >&2
      exit 125
    fi ;;
  run)
    if [ "$PULL_FAILURES" -gt 0 ] && [ ! -f "$PULL_COUNT" ]; then
      echo 'docker: toomanyrequests: Rate exceeded' >&2
      exit 125
    fi ;;
  exec)
    case "$*" in *'-h 127.0.0.1'*) ;; *) exit 0 ;; esac
    count=$(cat "$READY_COUNT" 2>/dev/null || echo 0)
    count=$((count + 1))
    echo "$count" > "$READY_COUNT"
    [ "$READY_AFTER" -gt 0 ] && [ "$count" -ge "$READY_AFTER" ] ;;
  logs) echo 'Postgres startup log' ;;
esac
''')
    docker.chmod(0o755)
    sleep = tmp_path / "sleep"
    sleep.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$SLEEP_LOG"\n')
    sleep.chmod(0o755)
    cache_root = tmp_path / "cache-root"
    tarball = cache_root / ".cache/aiw/postgres-image.tar"
    for name, inputs in (("backend-tests", {"database": "aiw_test"}),
                         ("release-checks", {"database": "aiw_ci"}),
                         ("release-smoke", {"database": "aiw_ci"})):
        job = workflow["jobs"][name]
        assert "services" not in job
        steps = {step.get("name"): step for step in job["steps"]}
        assert steps["Start Postgres"]["uses"] == "./.github/actions/start-postgres"
        assert steps["Start Postgres"]["with"] == inputs
        names = [step.get("name") for step in job["steps"]]
        assert steps["Wait for Postgres"] == {"name": "Wait for Postgres", "run": "bash .github/scripts/wait-postgres.sh"}
        first_use = {"backend-tests": "Run tests", "release-checks": "RLS / tenant-isolation suite (Postgres)",
                     "release-smoke": "Postgres migration gate"}[name]
        assert names.index("Start Postgres") < names.index("Wait for Postgres") < names.index(first_use)
    for ready_after, failures, succeeds, cached in (
        (1, 0, True, False), (3, 0, True, False), (0, 0, False, False),
        (1, 1, True, False), (1, 3, False, False), (1, 0, True, True),
    ):
        pull_count = tmp_path / "pull-count"
        ready_count = tmp_path / "ready-count"
        docker_log = tmp_path / "docker-log"
        sleep_log = tmp_path / "sleep-log"
        for path in (pull_count, ready_count, docker_log, sleep_log, tarball):
            path.unlink(missing_ok=True)
        if cached:
            tarball.parent.mkdir(parents=True, exist_ok=True)
            tarball.touch()
        result = subprocess.run(
            ["bash", "-e", "-o", "pipefail", "-c", script],
            env={
                **os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}",
                "POSTGRES_DB": "aiw_ci", "POSTGRES_COUNT": "2",
                "PULL_FAILURES": str(failures), "PULL_COUNT": str(pull_count),
                "READY_AFTER": str(ready_after), "READY_COUNT": str(ready_count),
                "DOCKER_LOG": str(docker_log), "SLEEP_LOG": str(sleep_log),
                "HOME": str(cache_root),
            },
            capture_output=True,
            text=True,
            timeout=5,
        )
        assert (result.returncode == 0) == succeeds, (ready_after, failures, result.stderr)
        if failures < 3:
            probes = [line for line in docker_log.read_text().splitlines() if line.startswith("exec ")]
            assert probes and set(probes) == {
                f"exec aiw-postgres-{index} pg_isready -h 127.0.0.1 -p 5432 -U aiw -d aiw_ci -t 1"
                for index in ((1, 2) if succeeds else (1,))
            }
            # The shared probe counter is past ready_after when the second container is checked.
            assert len(probes) == ready_after + 1 if succeeds else 1 < len(probes) <= 90
            if failures == 0 and ready_after != 1:
                assert set(sleep_log.read_text().splitlines()) == {"1"}
            if not succeeds:
                assert "Postgres startup log" in result.stdout
                assert "Postgres failed TCP readiness" in result.stderr
        if failures:
            assert int(pull_count.read_text()) == min(failures + 1, 3)
        if cached:
            assert not pull_count.exists()
            assert "Postgres image: cache hit" in result.stdout
        elif succeeds:
            assert "Postgres image: pulled" in result.stdout


def test_ci_workflows_declare_least_privilege_permissions():
    for name in ("api-ci", "secret-scan", "instant-navigation", "samples-a11y"):
        workflow = yaml.safe_load(
            (ROOT / ".github" / "workflows" / f"{name}.yml").read_text(encoding="utf-8")
        )
        assert workflow.get("permissions") == {"contents": "read"}, name


def test_ci_final_gate_rejects_failures_cancellations_and_unexpected_skips(tmp_path, monkeypatch):
    import os
    import subprocess

    monkeypatch.chdir(tmp_path)
    workflow = yaml.safe_load((ROOT / ".github/workflows/api-ci.yml").read_text())
    gate = workflow["jobs"]["ci"]
    assert gate["if"] == "always()"
    assert set(gate["needs"]) == set(workflow["jobs"]) - {"ci"}
    assert gate["steps"][0]["uses"].startswith("actions/checkout@")
    script = next(step["run"] for step in gate["steps"] if step.get("name") == "Require every planned check")
    jobs = ("BACKEND_CHECKS", "BACKEND_TESTS", "SCORING_TESTS", "FRONTEND_CHECKS", "FRONTEND_BUILD",
            "RELEASE_CHECKS", "RELEASE_SMOKE")
    base_env = {
        **os.environ,
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
        "CHECKS_RESULT": "success",
        "RUN_PLATFORM": "true",
        "RUN_TENANCY": "true",
        "FRONTEND_MODE": "full",
        **{f"{job}_RESULT": "success" for job in jobs},
    }
    skipped = {f"{job}_RESULT": "skipped" for job in jobs}
    cases = [
        ({}, True),
        ({"CHECKS_RESULT": "failure", "RUN_PLATFORM": ""}, False),
        ({"RUN_PLATFORM": ""}, False),
        ({"RUN_TENANCY": ""}, False),
        ({"RUN_TENANCY": "false", "RELEASE_CHECKS_RESULT": "skipped"}, True),
        ({"RUN_TENANCY": "false"}, False),
        ({"FRONTEND_MODE": ""}, False),
        ({"FRONTEND_MODE": "skip"}, False),
        ({"FRONTEND_MODE": "skip", "FRONTEND_CHECKS_RESULT": "skipped"}, True),
        ({"RUN_PLATFORM": "false", "RUN_TENANCY": "false", "FRONTEND_MODE": "skip", **skipped}, True),
        ({"RUN_PLATFORM": "false", "FRONTEND_MODE": "skip"}, False),
    ]
    for job in jobs:
        for outcome in ("failure", "cancelled", "skipped"):
            cases.append(({f"{job}_RESULT": outcome}, False))
    for overrides, passes in cases:
        result = subprocess.run(
            ["bash", "-e", "-o", "pipefail", "-c", script],
            cwd=ROOT,
            env={**base_env, **overrides}, capture_output=True, text=True,
        )
        assert (result.returncode == 0) is passes, (overrides, result.stdout, result.stderr)
    assert "| Workflow validation | success |\n" in (tmp_path / "summary.md").read_text()


def test_selected_frontend_keeps_the_existing_frontend_checks():
    workflow = yaml.safe_load((ROOT / ".github/workflows/api-ci.yml").read_text())
    jobs = workflow["jobs"]
    assert jobs["frontend-build"]["needs"] == "workflow-checks"
    assert jobs["frontend-build"]["if"] == "needs.workflow-checks.outputs.platform == 'true'"
    assert jobs["frontend-checks"]["needs"] == "workflow-checks"
    assert "needs.workflow-checks.outputs.frontend_mode == 'full'" in jobs["frontend-checks"]["if"]
    commands = {
        step["run"] for name in ("frontend-checks", "frontend-build")
        for step in jobs[name]["steps"] if "run" in step
    }
    assert {"npm run check:api-types", "npm run lint", "npm run typecheck", "npm run build",
            "npm run test -- --shard=${{ matrix.shard }}/3"} <= commands
    assert jobs["frontend-checks"]["strategy"] == {"fail-fast": False, "matrix": {"shard": [1, 2, 3]}}
    build_steps = {step.get("name"): step for step in jobs["frontend-build"]["steps"]}
    for name in ("API types drift check", "Lint", "Native TypeScript check"):
        assert "if" not in build_steps[name]
    for name in ("frontend-checks", "frontend-build"):
        steps = {step.get("name"): step for step in jobs[name]["steps"]}
        cache = steps["Restore node_modules"]
        assert cache["with"]["path"] == "apps/app/node_modules"
        assert "hashFiles('apps/app/package-lock.json')" in cache["with"]["key"]
        assert steps["Install dependencies"] == {
            "name": "Install dependencies", "run": "npm ci",
            "if": f"steps.{cache['id']}.outputs.cache-hit != 'true'",
        }


def test_backend_shards_keep_the_existing_tests_and_checks():
    jobs = yaml.safe_load((ROOT / ".github/workflows/api-ci.yml").read_text())["jobs"]
    shards = jobs["backend-tests"]
    assert shards["strategy"]["matrix"]["shard"] == [1, 2, 3, 4, 5, 6, 7, 8]
    assert shards["if"] == "needs.workflow-checks.outputs.platform == 'true'"
    assert shards["strategy"]["fail-fast"] is False
    assert shards["needs"] == "workflow-checks"
    steps = {step.get("name"): step for step in shards["steps"]}
    assert steps["Run tests"]["run"] == (
        "uv run --extra dev pytest -p scripts.pytest_shard --ci-shard ${{ matrix.shard }}/8 "
        "-n auto --max-warnings 0 --durations=25 --durations-min=0.5"
    )
    assert "if" not in steps["Run tests"]
    contracts = jobs["backend-checks"]
    assert contracts["needs"] == "workflow-checks"
    assert contracts["if"] == "needs.workflow-checks.outputs.platform == 'true'"
    assert any(step.get("run") == "uv run mypy" and "if" not in step for step in contracts["steps"])
    runs = {step.get("run") for step in contracts["steps"] if "if" not in step}
    assert "uv run ruff check apps/api/app apps/api/scripts packages/aiw-scoring" in runs
    assert not any("pytest" in run and "packages/aiw-scoring" in run for run in runs if run)


def test_scoring_shards_keep_the_package_suite_and_platform_plan():
    jobs = yaml.safe_load((ROOT / ".github/workflows/api-ci.yml").read_text())["jobs"]
    scoring = jobs["scoring-tests"]
    assert scoring["needs"] == "workflow-checks"
    assert scoring["if"] == "needs.workflow-checks.outputs.platform == 'true'"
    assert scoring["strategy"] == {"fail-fast": False, "matrix": {"shard": [1, 2]}}
    steps = {step.get("name"): step for step in scoring["steps"]}
    assert steps["Run tests"]["run"] == (
        "uv run pytest -p scripts.pytest_shard --ci-shard ${{ matrix.shard }}/2 "
        "-n auto packages/aiw-scoring"
    )
    assert "if" not in steps["Run tests"]
    assert steps["Sync dependencies"]["run"] == "uv sync --frozen --extra dev"
    gate = next(step for step in jobs["ci"]["steps"] if step.get("name") == "Require every planned check")
    assert gate["env"]["SCORING_TESTS_RESULT"] == "${{ needs.scoring-tests.result }}"


def test_tenancy_shards_and_release_smoke_keep_the_release_checks():
    jobs = yaml.safe_load((ROOT / ".github/workflows/api-ci.yml").read_text())["jobs"]
    shards = jobs["release-checks"]
    assert shards["strategy"] == {"fail-fast": False, "matrix": {"shard": [1, 2, 3, 4, 5, 6, 7, 8]}}
    assert shards["needs"] == "workflow-checks"
    assert shards["if"] == "needs.workflow-checks.outputs.platform == 'true' && needs.workflow-checks.outputs.tenancy == 'true'"
    steps = {step.get("name"): step for step in shards["steps"]}
    tenancy = steps["RLS / tenant-isolation suite (Postgres)"]
    assert "-p scripts.pytest_shard --ci-shard ${{ matrix.shard }}/8" in tenancy["run"]
    assert "apps/api/tests_tenancy_postgres" in tenancy["run"]
    assert "--max-warnings 0" in tenancy["run"]
    assert " -n " not in tenancy["run"]
    assert tenancy["env"]["AIW_TENANCY_TEST_REQUIRE_DB"] == "1"
    assert "if" not in tenancy
    smoke = jobs["release-smoke"]
    assert smoke["needs"] == "workflow-checks"
    assert smoke["if"] == "needs.workflow-checks.outputs.platform == 'true'"
    assert "strategy" not in smoke
    assert smoke["env"] == shards["env"]
    steps = {step.get("name"): step for step in smoke["steps"]}
    for name in ("Postgres migration gate", "Provision release-gate tenants", "Start API and worker",
                 "Wait for API health", "Staging smoke gate", "Load gate"):
        assert "if" not in steps[name]
    assert steps["Upload release-gate artifacts"]["if"] == "always()"
