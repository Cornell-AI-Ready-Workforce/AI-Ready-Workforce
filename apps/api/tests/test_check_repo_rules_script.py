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
TODAY = date.today().isoformat()
OLD = (date.today() - timedelta(days=30)).isoformat()
HEADER = "Status: canonical | Last verified: "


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
    _write(tmp_path, "spec.md", f"# Spec\n\n{HEADER}{OLD}\n\nbody\n\n## Empty part\n\n## Last part\n\ntext\n")
    _git(tmp_path, "add", "CLAUDE.md")
    _git(tmp_path, "commit", "-qm", "base")
    return tmp_path


@pytest.mark.parametrize(("path", "text", "expected"), [
    ("app/job.py", "# TODO: tidy this\n", "app/job.py:1: name an issue"),
    ("app/job.py", "x = 1  # FIXME later\n", "app/job.py:1: name an issue"),
    ("app/job.py", "# TODO(bob): tidy this\n", "app/job.py:1: name an issue"),
    ("app/job.py", "import os  # noqa\n", "app/job.py:1: name the suppressed rule"),
    ("app/job.py", "import os  # NOQA\n", "app/job.py:1: name the suppressed rule"),
    ("app/job.py", "x = f()  # type: ignore\n", "app/job.py:1: name the suppressed rule"),
    ("app/job.py", "x = f()  # pyright: ignore\n", "app/job.py:1: name the suppressed rule"),
    ("requirements.txt", "fastapi\n", "requirements.txt: dependencies go through uv"),
    ("apps/app/yarn.lock", "", "apps/app/yarn.lock: dependencies go through uv"),
    ("deploy/Dockerfile.api", "RUN pip install fastapi\n", "deploy/Dockerfile.api:1: install Python packages with uv"),
    ("deploy/Dockerfile.api", "RUN pip install --upgrade pip uv fastapi\n",
     "deploy/Dockerfile.api:1: install Python packages with uv"),
    ("deploy/Dockerfile.app", "RUN pnpm install\n", "deploy/Dockerfile.app:1: install with uv (Python) or npm"),
    ("docs/handoff-2026-12-01.md", "state\n", "docs/handoff-2026-12-01.md: no status or handoff files"),
    ("docs/HANDOVER.md", "state\n", "docs/HANDOVER.md: no status or handoff files"),
    ("docs/2026-12-01-progress-report.md", "state\n", "docs/2026-12-01-progress-report.md: no status or handoff"),
    ("STATUS.md", "state\n", "STATUS.md: no status or handoff files"),
    ("docs/weekly-status.md", "state\n", "docs/weekly-status.md: no status or handoff files"),
    ("apps/app/components/portal/row.tsx", "return (\n  <button\n    onClick={go}\n  >Go</button>\n)\n",
     "apps/app/components/portal/row.tsx:2: use the primitive"),
    ("apps/app/components/portal/row.tsx", "<button onClick={go}>Go</button>\n",
     "apps/app/components/portal/row.tsx:1: use the primitive from apps/app/components/ui, not a raw <button>"),
    ("apps/app/lib/aiw/field.tsx", "return <input value={v} />\n", "apps/app/lib/aiw/field.tsx:1: use the primitive"),
    ("app/job.py", "# see spec.md § Retired rules\n", "app/job.py:1: spec.md has no section for this reference"),
    ("guide.md", "[spec](spec.md#retired-rules)\n", "guide.md:1: spec.md has no section for this reference"),
    ("app/job.py", "# see spec.md § Empty part\n", "app/job.py:1: the section is empty: spec.md § Empty"),
    ("app/job.py", "# see architecture/gone.md § Jobs\n", "app/job.py:1: architecture/gone.md is not a tracked document"),
    ("app/job.py", "# see architecture/gone.md for the rule\n", "app/job.py:1: architecture/gone.md is not a tracked document"),
    ("apps/api/x.py", "# see ../../architecture/gone.md § Jobs\n", "apps/api/x.py:1: ../../architecture/gone.md is not a tracked"),
    ("guide.md", "[the guide](docs/missing.md)\n", "guide.md:1: the link target docs/missing.md is not a tracked"),
    ("DESIGN.md", f"# UI\n\n{HEADER}{TODAY} ({'L1: a change; ' * 12})\n", "DESIGN.md: lines 1 to 5 need one line"),
    ("architecture/jobs.md", "# Jobs\n\nNo header here.\n", "architecture/jobs.md: lines 1 to 5 need one line"),
    ("DESIGN.md", f"# UI\n\n{HEADER}2999-01-01\n", "DESIGN.md: the Last verified date 2999-01-01 is in the future"),
    ("DESIGN.md", f"# UI\n\n{HEADER}2026-13-45\n", "DESIGN.md: the Last verified date 2026-13-45 is not a calendar date"),
])
def test_tree_rule_names_the_file_and_the_fix(repo, path, text, expected):
    _write(repo, path, text)
    result = _check(repo, "--staged")
    assert result.returncode == 1
    assert expected in result.stderr


def test_allowed_forms_pass(repo):
    _write(repo, "app/job.py", "# TODO(#12): tidy this\n# FIXME(WS4 slice 2): race\n# TODO see #77\n# TODO(L538 step): later\n"
                               "import os  # noqa: F401 (registers the plugin)\n"
                               "x = f()  # type: ignore[arg-type] - upstream stub is wrong\n"
                               'STATE = "TODO"\n')
    _write(repo, "deploy/Dockerfile.api", "RUN pip install --no-cache-dir uv\nRUN python -m pip install 'uv==0.13.5'\n"
                                          "RUN pip install --upgrade pip uv\nRUN uv pip install -e .\n"
                                          "RUN pip install --index-url https://pypi.org/simple uv \\\n    && uv sync\n")
    _write(repo, "apps/app/components/ui/button.tsx", "<button {...props} />\n")
    _write(repo, "apps/app/components/portal/note.tsx", "// a <button> in a comment\nconst html = '<button>'\n")
    _write(repo, "apps/api/tests/fixtures/pack/requirements.txt", "data\n")
    _write(repo, "apps/app/components/portal/status-badge.tsx", "export const a = 1\n")
    _write(repo, "docs/http-status-codes.md", "codes\n")
    _write(repo, "guide.md", "# Guide\n\n## 4. Parts and states\n\ntext\n\n### 4.2 Sub part\n\ntext\n\n"
                             "[spec](spec.md#spec), [root](/spec.md), [codes](docs/http-status-codes.md), private.md § Elsewhere\n"
                             "https://github.com/pallets/flask/blob/main/README.md#a-simple-example\n")
    _write(repo, "app/view.py", "# spec.md § Spec, guide.md §4, guide.md §4.2 and guide.md § Parts\n")
    result = _check(repo, "--staged")
    assert result.returncode == 0, result.stderr


def test_staged_mode_reads_the_index_not_the_work_tree(repo):
    _write(repo, "app/job.py", "# TODO: tidy this\n")
    (repo / "app/job.py").write_text("x = 1\n")
    assert "app/job.py:1: name an issue" in _check(repo, "--staged").stderr
    _write(repo, "app/job.py", "x = 1\n")
    (repo / "app/other.py").parent.mkdir(exist_ok=True)
    _write(repo, "app/other.py", "y = 1\n")
    (repo / "app/other.py").write_text("# TODO: not staged\n")
    assert _check(repo, "--staged").returncode == 0


def test_claude_file_must_link_to_the_agent_rules(repo):
    (repo / "CLAUDE.md").unlink()
    _write(repo, "CLAUDE.md", "a second copy\n")
    result = _check(repo, "--staged")
    assert "CLAUDE.md: must be a symlink to AGENTS.md" in result.stderr


def test_changed_canon_doc_needs_a_current_header_date(repo):
    _write(repo, "spec.md", f"# Spec\n\n{HEADER}{OLD}\n\nnew body\n")
    assert "spec.md: bump the Last verified date" in _check(repo, "--staged").stderr
    _git(repo, "commit", "-qm", "edit the spec")
    assert "spec.md: bump the Last verified date" in _check(repo, "--base", "HEAD^").stderr
    _write(repo, "spec.md", f"# Spec\n\n{HEADER}{TODAY}\n\nnew body\n")
    assert _check(repo, "--staged").returncode == 0
    _git(repo, "commit", "-qm", "bump the header")
    assert _check(repo, "--base", "HEAD^^").returncode == 0


def test_added_suppression_needs_a_reason_and_existing_ones_stay(repo):
    _write(repo, "app/old.py", "import os  # noqa: F401\n")
    _git(repo, "commit", "-qm", "existing suppression")
    _write(repo, "app/new.py", "import os  # noqa: F401\nimport re  # noqa: F401 (re-exported)\n"
                               'import sys; x = "#literal"  # noqa: F401, E702\n')
    result = _check(repo, "--staged")
    assert result.returncode == 1
    assert result.stderr.count("give the reason on the same line") == 2
    assert "app/new.py: give the reason on the same line: import os  # noqa: F401" in result.stderr


@pytest.mark.parametrize("line", [
    "Co-Authored-By: Claude <noreply@anthropic.com>",
    "Co-authored-by: Claude Opus 4.5 <claude@example.com>",
    "Co-authored-by: Copilot <175728472+Copilot@users.noreply.github.com>",
    "Signed-off-by: Claude <noreply@anthropic.com>",
    "Assisted-by: Claude Opus",
    "Co-authored-by: claude[bot] <209825114+claude[bot]@users.noreply.github.com>",
    "Co-authored-by: chatgpt-codex-connector[bot] <199175422+chatgpt-codex-connector[bot]@users.noreply.github.com>",
    "Generated with OpenAI Codex",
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
    # A push run on main cannot repair a message, so that run leaves the messages out.
    assert _check(repo, "--base", "HEAD^", "--no-messages").returncode == 0


@pytest.mark.parametrize("line", [
    "Co-authored-by: Dana Reyes <dana@example.com>",
    "Co-authored-by: Devin Patel <devin@example.com>",
    "Co-authored-by: Claude Dupont <c@example.com>",
    "Co-authored-by: Ana Cursor <a@example.com>",
    "Co-authored-by: dependabot[bot] <49699333+dependabot[bot]@users.noreply.github.com>",
    "Generated with openapi-typescript 7.4",
    "Types generated with the new script.",
])
def test_human_co_authors_and_generator_notes_pass(repo, line, tmp_path_factory):
    message = tmp_path_factory.mktemp("msg") / "COMMIT_EDITMSG"
    message.write_text(f"Fix the reader\n\n{line}\n")
    assert _check(repo, "--commit-msg", str(message)).returncode == 0


@pytest.mark.parametrize("args", [(), ("--rootdir=.",)])
def test_backend_pytest_refuses_a_run_from_apps_api(args):
    result = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", *args, "tests/test_ci_plan.py"],
                            cwd=ROOT / "apps" / "api", capture_output=True, text=True)
    assert result.returncode == 4
    assert "Run backend pytest from the repository root" in result.stderr
