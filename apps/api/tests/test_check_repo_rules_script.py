"""check_repo_rules.py: each rule fails on its violation and passes on the allowed form."""

from __future__ import annotations

from datetime import date, timedelta
import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "apps" / "api" / "scripts" / "check_repo_rules.py"
OLD = (date.today() - timedelta(days=30)).isoformat()


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


def _write(repo: Path, path: str, text: str) -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)
    _git(repo, "add", path)


def _check(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=repo, capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test")
    _write(tmp_path, "AGENTS.md", "rules\n")
    os.symlink("AGENTS.md", tmp_path / "CLAUDE.md")
    _write(tmp_path, "spec.md", f"# Spec\n\nStatus: canonical | Last verified: {OLD}\n\nbody\n")
    _git(tmp_path, "add", "CLAUDE.md")
    _git(tmp_path, "commit", "-qm", "base")
    return tmp_path


@pytest.mark.parametrize(("path", "text", "expected"), [
    ("app/job.py", "# TODO: tidy this\n", "app/job.py:1: name an issue"),
    ("app/job.py", "x = 1  # FIXME later\n", "app/job.py:1: name an issue"),
    ("app/job.py", "import os  # noqa\n", "app/job.py:1: name the suppressed rule"),
    ("app/job.py", "x = f()  # type: ignore\n", "app/job.py:1: name the suppressed rule"),
    ("requirements.txt", "fastapi\n", "requirements.txt: dependencies go through uv"),
    ("apps/app/yarn.lock", "", "apps/app/yarn.lock: dependencies go through uv"),
    ("deploy/Dockerfile.api", "RUN pip install fastapi\n", "deploy/Dockerfile.api:1: install Python packages with uv"),
    ("docs/handoff-2026-12-01.md", "state\n", "docs/handoff-2026-12-01.md: no status or handoff files"),
    ("STATUS.md", "state\n", "STATUS.md: no status or handoff files"),
    ("apps/app/components/portal/row.tsx", "<button onClick={go}>Go</button>\n",
     "apps/app/components/portal/row.tsx:1: use the primitive from apps/app/components/ui, not a raw <button>"),
    ("app/job.py", "# see spec.md § Retired rules\n", "app/job.py:1: spec.md has no section for this reference"),
    ("guide.md", "[spec](spec.md#retired-rules)\n", "guide.md:1: spec.md has no section for this reference"),
    ("DESIGN.md", f"# UI\n\nStatus: canonical | Last verified: {date.today()} ({'L1: a change; ' * 12})\n",
     "DESIGN.md: keep the Last verified line to the date"),
])
def test_tree_rule_names_the_file_and_the_fix(repo, path, text, expected):
    _write(repo, path, text)
    result = _check(repo, "--staged")
    assert result.returncode == 1
    assert expected in result.stderr


def test_allowed_forms_pass(repo):
    _write(repo, "app/job.py", "# TODO(#12): tidy this\n# FIXME(WS4 slice 2): race\n# TODO see #77\n"
                               "import os  # noqa: F401 (registers the plugin)\n"
                               "x = f()  # type: ignore[arg-type] - upstream stub is wrong\n")
    _write(repo, "deploy/Dockerfile.api", "RUN pip install --no-cache-dir uv\n")
    _write(repo, "apps/app/components/ui/button.tsx", "<button {...props} />\n")
    _write(repo, "apps/api/tests/fixtures/pack/requirements.txt", "data\n")
    _write(repo, "apps/app/components/portal/status-badge.tsx", "export const a = 1\n")
    _write(repo, "guide.md", "# Guide\n\n## 4. Parts and states\n\n[spec](spec.md#spec), private.md § Elsewhere\n")
    _write(repo, "app/view.py", "# spec.md § Spec, guide.md §4 and guide.md § Parts\n")
    result = _check(repo, "--staged")
    assert result.returncode == 0, result.stderr


def test_claude_file_must_link_to_the_agent_rules(repo):
    (repo / "CLAUDE.md").unlink()
    _write(repo, "CLAUDE.md", "a second copy\n")
    result = _check(repo, "--staged")
    assert "CLAUDE.md: must be a symlink to AGENTS.md" in result.stderr


def test_changed_canon_doc_needs_a_current_header_date(repo):
    _write(repo, "spec.md", f"# Spec\n\nStatus: canonical | Last verified: {OLD}\n\nnew body\n")
    assert "spec.md: bump the Last verified date" in _check(repo, "--staged").stderr
    _git(repo, "commit", "-qm", "edit the spec")
    assert "spec.md: bump the Last verified date" in _check(repo, "--base", "HEAD^").stderr
    _write(repo, "spec.md", f"# Spec\n\nStatus: canonical | Last verified: {date.today().isoformat()}\n\nnew body\n")
    assert _check(repo, "--staged").returncode == 0
    _git(repo, "commit", "-qm", "bump the header")
    assert _check(repo, "--base", "HEAD^^").returncode == 0


def test_added_suppression_needs_a_reason_and_existing_ones_stay(repo):
    _write(repo, "app/old.py", "import os  # noqa: F401\n")
    _git(repo, "commit", "-qm", "existing suppression")
    _write(repo, "app/new.py", "import os  # noqa: F401\nimport re  # noqa: F401 (re-exported)\n")
    result = _check(repo, "--staged")
    assert result.returncode == 1
    assert result.stderr.count("give the reason on the same line") == 1
    assert "app/new.py: give the reason on the same line: import os  # noqa: F401" in result.stderr


def test_one_side_of_a_validator_pair_fails_and_both_sides_pass(repo):
    _write(repo, "apps/api/app/core/output_html_styles.py", "x = 1\n")
    result = _check(repo, "--staged")
    assert result.returncode == 1
    assert ("apps/api/app/core/output_html_styles.py: its mirror apps/app/lib/aiw/output-html/css-styles.ts "
            "did not change") in result.stderr
    _write(repo, "apps/app/lib/aiw/output-html/css-styles.ts", "export const x = 1\n")
    assert _check(repo, "--staged").returncode == 0
    _git(repo, "commit", "-qm", "both sides")
    _write(repo, "apps/app/lib/aiw/output-html/css-styles.ts", "export const x = 2\n")
    _git(repo, "commit", "-qm", "browser side only")
    assert "css-styles.ts: its mirror apps/api/app/core/output_html_styles.py" in _check(repo, "--base", "HEAD^").stderr


@pytest.mark.parametrize("line", [
    "Co-Authored-By: Claude <noreply@anthropic.com>",
    "Claude-Session: 0123",
    "Generated with [Claude Code](https://claude.com/claude-code)",
])
def test_ai_attribution_lines_fail_in_the_hook_and_in_a_range(repo, line, tmp_path_factory):
    message = tmp_path_factory.mktemp("msg") / "COMMIT_EDITMSG"
    message.write_text(f"Fix the reader\n\nWhy it broke.\n\n{line}\n# a comment line git strips\n")
    result = _check(repo, "--commit-msg", str(message))
    assert result.returncode == 1 and "remove the AI attribution or session line" in result.stderr
    _git(repo, "commit", "-q", "--allow-empty", "-m", f"Fix the reader\n\n{line}")
    assert "remove the AI attribution or session line" in _check(repo, "--base", "HEAD^").stderr


def test_a_human_co_author_passes(repo, tmp_path_factory):
    message = tmp_path_factory.mktemp("msg") / "COMMIT_EDITMSG"
    message.write_text("Fix the reader\n\nCo-authored-by: Dana Reyes <dana@example.com>\n")
    assert _check(repo, "--commit-msg", str(message)).returncode == 0


def test_backend_pytest_refuses_a_run_from_apps_api():
    result = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "tests/test_ci_plan.py"],
                            cwd=ROOT / "apps" / "api", capture_output=True, text=True)
    assert result.returncode == 4
    assert "Run backend pytest from the repository root" in result.stderr
