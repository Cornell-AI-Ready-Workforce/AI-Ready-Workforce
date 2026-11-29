import os
from pathlib import Path
import subprocess

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[3]
WORKFLOW_PATH = ROOT / ".github/workflows/release-tag.yml"


def test_release_tag_dispatches_only_version_tag_pushes_without_aws_access() -> None:
    workflow = yaml.safe_load(WORKFLOW_PATH.read_text())
    assert workflow["name"] == "Release tag"
    assert workflow.get("on", workflow.get(True)) == {
        "push": {"tags": ["v[0-9]+.[0-9]+.[0-9]+"]},
    }
    assert workflow["permissions"] == {"actions": "write", "contents": "read"}
    assert workflow["concurrency"] == {
        "group": "release-tag-${{ github.ref_name }}", "cancel-in-progress": False,
    }
    job, = workflow["jobs"].values()
    assert job["runs-on"] == "ubuntu-latest"
    assert "permissions" not in job
    step, = job["steps"]
    assert "uses" not in step
    assert step["env"] == {
        "GH_TOKEN": "${{ github.token }}", "GH_REPO": "${{ github.repository }}",
    }


@pytest.mark.parametrize("status", [0, 1])
def test_release_tag_dispatch_command_and_failure_recovery(tmp_path, status) -> None:
    workflow = yaml.safe_load(WORKFLOW_PATH.read_text())
    job, = workflow["jobs"].values()
    step, = job["steps"]
    calls = tmp_path / "calls"
    result = subprocess.run(
        ["bash", "-c", r'''
gh() {
  printf '%s\n' "$@" >"$CALLS"
  return "$STATUS"
}
''' + step["run"]],
        env={**os.environ, "CALLS": str(calls), "STATUS": str(status), "GITHUB_REF_NAME": "v0.1.1"},
        capture_output=True, text=True, timeout=5,
    )
    assert calls.read_text().splitlines() == [
        "workflow", "run", "deploy-staging.yml", "--ref", "main",
        "-f", "revision=v0.1.1", "-f", "confirmation=deploy-staging",
    ]
    assert (result.returncode == 0) is (status == 0)
    if status:
        for expected in ("dispatch failed", "deploy-staging.yml", "main", "by hand", "revision=v0.1.1", "confirmation=deploy-staging"):
            assert expected in result.stderr
