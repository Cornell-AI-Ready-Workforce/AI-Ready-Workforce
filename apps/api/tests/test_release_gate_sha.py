from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/release_gate_sha.py"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.mark.parametrize(
    ("merge", "paths"),
    [
        (False, []),
        (False, ["CHANGELOG.md"]),
        (True, [".release-please-manifest.json", "CHANGELOG.md"]),
        (True, ["CHANGELOG.md", "apps/api/runtime.py"]),
        (True, []),
    ],
    ids=["ordinary", "metadata", "metadata-merge", "code-merge", "empty-merge"],
)
def test_gate_uses_release_commit_even_for_release_metadata_merges(
    tmp_path: Path, merge: bool, paths: list[str]
) -> None:
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "release-test@example.com")
    _git(tmp_path, "config", "user.name", "Release Test")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    _git(tmp_path, "commit", "--allow-empty", "-m", "root")
    if merge:
        _git(tmp_path, "checkout", "-b", "release")
    for relative in paths:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("release\n")
    if merge or paths:
        _git(tmp_path, "add", ".")
        _git(tmp_path, "commit", "--allow-empty", "-m", "release")
    if merge:
        _git(tmp_path, "checkout", "main")
        # Make the first parent differ from the branch point.
        _git(tmp_path, "commit", "--allow-empty", "-m", "main work")
        _git(tmp_path, "merge", "--no-ff", "release", "-m", "release merge")
    release = _git(tmp_path, "rev-parse", "HEAD")

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--release-sha", release[:12], "--repo", str(tmp_path)],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["release_sha"] == release
    assert payload["gate_sha"] == release
    assert isinstance(payload["reason"], str) and payload["reason"]


def test_unknown_release_fails_without_gate_json(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-b", "main")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--release-sha", "missing", "--repo", str(tmp_path)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert not result.stdout
    assert "release gate failed" in result.stderr
