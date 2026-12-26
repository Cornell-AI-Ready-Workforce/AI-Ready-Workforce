"""The CI scripts that start Postgres and run the tenancy shards."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize("code", [0, 1])
def test_postgres_starts_in_the_background_and_the_wait_returns_its_exit_code(tmp_path, code):
    action = yaml.safe_load((ROOT / ".github/actions/start-postgres/action.yml").read_text())
    start = next(step for step in action["runs"]["steps"] if step["name"] == "Start Postgres")
    assert start["env"] == {"POSTGRES_DB": "${{ inputs.database }}", "POSTGRES_COUNT": "${{ inputs.count }}"}
    scripts = tmp_path / ".github/scripts"
    scripts.mkdir(parents=True)
    (scripts / "start-postgres.sh").write_text(f"sleep 1\necho 'startup log'\nexit {code}\n")
    env = {**os.environ, "RUNNER_TEMP": str(tmp_path)}
    subprocess.run(["bash", "-e", "-o", "pipefail", "-c", start["run"]], cwd=tmp_path, env=env, check=True, timeout=5)
    wait = subprocess.run(["bash", str(ROOT / ".github/scripts/wait-postgres.sh")], env=env,
                          capture_output=True, text=True, timeout=10)
    assert (wait.returncode, wait.stdout) == (code, "startup log\n")


@pytest.mark.parametrize("failing", [None, "3", "8"])
def test_tenancy_jobs_run_every_shard_on_its_own_database_and_fail_closed(tmp_path, failing):
    probe = tmp_path / "probe"
    probe.write_text(
        '#!/bin/sh\necho "$AIW_TENANCY_TEST_ADMIN_URL $*" >> "$PROBE_LOG"\n'
        'case "$*" in *"--ci-shard $FAILING/8") exit 1 ;; esac\n'
    )
    probe.chmod(0o755)
    log = tmp_path / "log"
    codes = {}
    for job in ("1", "2", "3"):
        codes[job] = subprocess.run(
            ["bash", str(ROOT / ".github/scripts/run-tenancy-shards.sh"), job, str(probe), "suite"],
            env={**os.environ, "RUNNER_TEMP": str(tmp_path), "PROBE_LOG": str(log), "FAILING": failing or "none"},
            capture_output=True, text=True, timeout=10,
        ).returncode
    assert codes == {"1": int(failing == "3"), "2": int(failing == "8"), "3": 1}
    assert sorted(log.read_text().splitlines()) == sorted(
        f"postgresql+psycopg://aiw:aiw@127.0.0.1:{5432 + (shard - 1) % 4}/aiw_ci suite --ci-shard {shard}/8"
        for shard in range(1, 9)
    )


def test_api_ci_runs_rls_isolation_suite(tmp_path):
    """Tenancy must select its ephemeral database instead of inheriting release URLs."""
    workflow = yaml.safe_load((ROOT / ".github/workflows/api-ci.yml").read_text())
    step = next(step for step in workflow["jobs"]["release-checks"]["steps"]
                if step.get("name") == "RLS / tenant-isolation suite (Postgres)")
    probe = tmp_path / "capture_environment.py"
    probe.write_text(
        "import os, json\n"
        "keys = ('AIW_DATABASE_URL', 'AIW_DATABASE_OWNER_URL', "
        "'AIW_TENANCY_TEST_ADMIN_URL', 'AIW_TENANCY_TEST_REQUIRE_DB')\n"
        "print(json.dumps({key: os.environ[key] for key in keys if key in os.environ}))\n"
    )
    uv = tmp_path / "uv"
    uv.write_text(
        f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(probe))}\n"
    )
    uv.chmod(0o755)
    result = subprocess.run(
        ["bash", "-e", "-o", "pipefail", "-c", step["run"].replace("${{ matrix.job }}", "2")],
        cwd=ROOT,
        env={**os.environ, **step["env"], "RUNNER_TEMP": str(tmp_path), "PATH": f"{tmp_path}:{os.environ['PATH']}",
             "AIW_DATABASE_URL": "wrong-runtime-db", "AIW_DATABASE_OWNER_URL": "wrong-owner-db"},
        capture_output=True, text=True, check=True,
    )
    environments = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
    # Each process needs its own cluster, because the runtime role is cluster-wide.
    assert environments == [
        {"AIW_TENANCY_TEST_ADMIN_URL": f"postgresql+psycopg://aiw:aiw@127.0.0.1:{port}/aiw_ci",
         "AIW_TENANCY_TEST_REQUIRE_DB": "1"}
        for port in (5432, 5433, 5434, 5435)
    ]
