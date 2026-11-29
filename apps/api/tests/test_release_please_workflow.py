"""Release automation contracts; package versions remain static after bootstrap.

The manifest equals package versions only before the first release changelog.
Later release PRs advance the manifest without changing either package version.
"""

from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[3]


def test_release_please_manages_prs_and_github_releases_on_main() -> None:
    path = ROOT / ".github/workflows/release-please.yml"
    workflow = yaml.safe_load(path.read_text())
    assert workflow.get("on", workflow.get(True)) == {"push": {"branches": ["main"]}}
    assert workflow["permissions"] == {
        "contents": "write", "pull-requests": "write", "issues": "write",
    }
    job, = workflow["jobs"].values()
    assert job["runs-on"] == "ubuntu-latest"
    step, = job["steps"]
    assert step["uses"] == (
        "googleapis/release-please-action@45996ed1f6d02564a971a2fa1b5860e934307cf7"
    )
    assert "45996ed1f6d02564a971a2fa1b5860e934307cf7 # v5.0.0" in path.read_text()
    assert step["with"] == {
        "token": "${{ secrets.RELEASE_PLEASE_TOKEN || secrets.GITHUB_TOKEN }}",
        "config-file": "release-please-config.json",
        "manifest-file": ".release-please-manifest.json",
    }
    assert "# Use a PAT or GitHub App token so Release Please PR updates are" in path.read_text()
    assert "# attributed to a trusted actor and pull_request CI can run normally." in path.read_text()
