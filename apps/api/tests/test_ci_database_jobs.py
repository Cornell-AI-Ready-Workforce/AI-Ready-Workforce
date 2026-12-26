"""The CI scripts that start Postgres and run the tenancy shards."""
import os
from pathlib import Path
import subprocess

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
