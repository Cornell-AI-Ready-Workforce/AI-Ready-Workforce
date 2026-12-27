from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "apps" / "api" / "scripts" / "check_file_size.py"
BASELINE = "apps/api/scripts/file_size_baseline.json"
CAP = 20_000


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


def _write(repo: Path, path: str, size: int) -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x" * size)
    _git(repo, "add", path)


def _check(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=repo, capture_output=True, text=True)


def _repo(tmp_path: Path, baseline: dict[str, int]) -> Path:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test")
    for path, size in baseline.items():
        _write(tmp_path, path, size)
    (tmp_path / BASELINE).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / BASELINE).write_text(json.dumps(baseline))
    _git(tmp_path, "add", BASELINE)
    _git(tmp_path, "commit", "-qm", "base")
    return tmp_path


def test_new_file_over_cap_fails_and_at_cap_passes(tmp_path):
    repo = _repo(tmp_path, {})
    _write(repo, "app/ok.py", CAP)
    assert _check(repo, "--staged").returncode == 0
    _write(repo, "app/big.py", CAP + 1)
    result = _check(repo, "--staged")
    assert result.returncode == 1
    assert "app/big.py: 20001 bytes" in result.stderr
    assert "Split these files or delete dead content; do not compress code or prose to fit:" in result.stderr


def test_generated_vendored_and_data_files_are_ignored(tmp_path):
    repo = _repo(tmp_path, {})
    for path in ("uv.lock", "app/data.json", "apps/api/fixtures/case.md", "CHANGELOG.md",
                 "contracts/api/openapi.yaml", "apps/app/lib/aiw/api-schema.d.ts", "apps/app/public/deck.html",
                 "examples/assessments/mint-manifests/ai-fluency-recovery-day-v3/materials/attempt_1/"
                 "reviewer/facilitator_key.md.metadata.yaml"):
        _write(repo, path, CAP * 2)
    assert _check(repo, "--staged").returncode == 0


def test_baselined_file_grows_only_within_the_slack_and_keeps_its_entry(tmp_path):
    repo = _repo(tmp_path, {"app/legacy.py": 30_000})
    base = _git(repo, "rev-parse", "HEAD").strip()
    _write(repo, "app/legacy.py", 30_500)
    assert _check(repo, "--staged").returncode == 0
    _git(repo, "commit", "-qm", "small growth")
    assert json.loads(_git(repo, "show", f"HEAD:{BASELINE}")) == {"app/legacy.py": 30_000}
    assert _check(repo, "--base", base).returncode == 0
    _write(repo, "app/legacy.py", 30_501)
    result = _check(repo, "--staged")
    assert result.returncode == 1
    assert "exceeds its baseline of 30000 bytes by more than 500" in result.stderr


def test_shrinking_lowers_and_stages_the_baseline(tmp_path):
    repo = _repo(tmp_path, {"app/legacy.py": 30_000, "app/split.py": 25_000})
    _write(repo, "app/legacy.py", 26_000)
    _write(repo, "app/split.py", 1_000)
    assert _check(repo, "--staged").returncode == 0
    assert json.loads(_git(repo, "show", f":{BASELINE}")) == {"app/legacy.py": 26_000}


def test_rename_keeps_the_baseline_entry(tmp_path):
    repo = _repo(tmp_path, {"app/legacy.py": 30_000})
    _git(repo, "mv", "app/legacy.py", "app/moved.py")
    _write(repo, "app/moved.py", 30_400)
    assert _check(repo, "--staged").returncode == 0
    assert json.loads(_git(repo, "show", f":{BASELINE}")) == {"app/moved.py": 30_000}
    _git(repo, "commit", "-qm", "rename and grow")
    assert _check(repo, "--base", "HEAD^").returncode == 0


def test_ci_uses_the_base_revision_baseline(tmp_path):
    repo = _repo(tmp_path, {"app/legacy.py": 30_000})
    base = _git(repo, "rev-parse", "HEAD").strip()
    _write(repo, "app/legacy.py", 40_000)
    (repo / BASELINE).write_text(json.dumps({"app/legacy.py": 40_000}))
    _git(repo, "add", BASELINE)
    _git(repo, "commit", "-qm", "raise limit")
    result = _check(repo, "--base", base)
    assert result.returncode == 1
    assert "app/legacy.py: 40000 bytes" in result.stderr


def test_ci_rejects_a_baseline_that_was_not_lowered(tmp_path):
    repo = _repo(tmp_path, {"app/legacy.py": 30_000})
    base = _git(repo, "rev-parse", "HEAD").strip()
    _write(repo, "app/legacy.py", 25_000)
    _git(repo, "commit", "-qm", "shrink without the hook")
    result = _check(repo, "--base", base)
    assert result.returncode == 1
    assert f"{BASELINE}: app/legacy.py is 30000, expected 25000" in result.stderr


def test_ci_rejects_a_baseline_only_increase(tmp_path):
    repo = _repo(tmp_path, {"app/legacy.py": 30_000})
    base = _git(repo, "rev-parse", "HEAD").strip()
    (repo / BASELINE).write_text(json.dumps({"app/legacy.py": 40_000}))
    _git(repo, "add", BASELINE)
    _git(repo, "commit", "-qm", "raise limit only")
    result = _check(repo, "--base", base)
    assert result.returncode == 1
    assert f"{BASELINE}: app/legacy.py is 40000, expected 30000" in result.stderr


def test_ci_accepts_a_baseline_lowered_by_the_hook(tmp_path):
    repo = _repo(tmp_path, {"app/legacy.py": 30_000})
    base = _git(repo, "rev-parse", "HEAD").strip()
    _write(repo, "app/legacy.py", 25_000)
    assert _check(repo, "--staged").returncode == 0
    _git(repo, "commit", "-qm", "shrink with the hook")
    assert _check(repo, "--base", base).returncode == 0


def test_an_empty_baseline_is_authoritative(tmp_path):
    repo = _repo(tmp_path, {})
    base = _git(repo, "rev-parse", "HEAD").strip()
    _write(repo, "app/big.py", 40_000)
    (repo / BASELINE).write_text(json.dumps({"app/big.py": 40_000}))
    _git(repo, "add", BASELINE)
    assert _check(repo, "--staged").returncode == 1
    _git(repo, "commit", "-qm", "self-granted allowance")
    assert _check(repo, "--base", base).returncode == 1


def test_git_hooks_are_covered(tmp_path):
    repo = _repo(tmp_path, {})
    _write(repo, ".githooks/pre-commit", CAP + 1)
    result = _check(repo, "--staged")
    assert result.returncode == 1
    assert ".githooks/pre-commit: 20001 bytes" in result.stderr


def test_canon_docs_are_not_covered(tmp_path):
    repo = _repo(tmp_path, {})
    for path in ("architecture.md", "architecture/jobs.md", "spec.md", "DESIGN.md"):
        _write(repo, path, CAP + 1)
    assert _check(repo, "--staged").returncode == 0


def test_python_import_lines_do_not_count(tmp_path):
    repo = _repo(tmp_path, {})
    imports = "from app.a import (\n    b,\n)\nimport os\n"
    _write(repo, "app/legacy.py", 0)
    (repo / "app/legacy.py").write_text(imports * 2000 + "x = 1\n" * (CAP // 6))
    _git(repo, "add", "app/legacy.py")
    assert _check(repo, "--staged").returncode == 0
    script = 'SCRIPT = """\n    from app.a import b\n    x = 1\n"""\n'
    (repo / "app/legacy.py").write_text(script * (CAP // 60) + "x = 1\n" * (CAP // 12))
    _git(repo, "add", "app/legacy.py")
    assert _check(repo, "--staged").returncode == 0
    (repo / "app/legacy.py").write_text("y = 1\n" * (CAP // 6 + 1))
    _git(repo, "add", "app/legacy.py")
    assert _check(repo, "--staged").returncode == 1


def _policy(repo: Path, excluded_suffix: str) -> None:
    """Commit a stand-in for an earlier check_file_size.py whose policy skips one suffix."""
    path = "apps/api/scripts/check_file_size.py"
    (repo / path).write_text(f"def covered(path):\n    return not path.endswith({excluded_suffix!r})\n")
    _git(repo, "add", path)


def test_a_coverage_change_records_unchanged_newly_covered_files(tmp_path):
    repo = _repo(tmp_path, {})
    _write(repo, "infra/main.tf", 30_000)
    _policy(repo, ".tf")
    _git(repo, "commit", "-qm", "terraform not covered yet")
    base = _git(repo, "rev-parse", "HEAD").strip()
    _policy(repo, ".none")
    assert _check(repo, "--staged").returncode == 0
    assert json.loads(_git(repo, "show", f":{BASELINE}")) == {"infra/main.tf": 30_000}
    _git(repo, "commit", "-qm", "cover terraform")
    assert _check(repo, "--base", base).returncode == 0


def test_an_unchanged_covered_file_cannot_gain_an_allowance(tmp_path):
    repo = _repo(tmp_path, {})
    _policy(repo, ".none")
    _git(repo, "commit", "-qm", "policy")
    _git(repo, "commit", "-qm", "noop", "--allow-empty")
    (repo / "app").mkdir()
    (repo / "app/legacy.py").write_text("x" * 30_000)
    _git(repo, "add", "app/legacy.py")
    _git(repo, "commit", "-qm", "oversized file added without the hook")
    base = _git(repo, "rev-parse", "HEAD").strip()
    (repo / BASELINE).write_text(json.dumps({"app/legacy.py": 30_000}))
    _git(repo, "add", BASELINE)
    _git(repo, "commit", "-qm", "self-granted allowance")
    result = _check(repo, "--base", base)
    assert result.returncode == 1
    assert "app/legacy.py: 30000 bytes" in result.stderr


def test_ci_accepts_lowering_an_unchanged_file(tmp_path):
    repo = _repo(tmp_path, {"app/legacy.py": 30_000})
    _write(repo, "app/legacy.py", 25_000)
    _git(repo, "commit", "-qm", "shrink without the hook")
    base = _git(repo, "rev-parse", "HEAD").strip()
    (repo / BASELINE).write_text(json.dumps({"app/legacy.py": 25_000}))
    _git(repo, "add", BASELINE)
    _git(repo, "commit", "-qm", "lower the stale entry")
    assert _check(repo, "--base", base).returncode == 0


def test_deleting_the_baseline_is_rejected_and_restored(tmp_path):
    repo = _repo(tmp_path, {})
    base = _git(repo, "rev-parse", "HEAD").strip()
    _git(repo, "rm", "-q", BASELINE)
    assert _check(repo, "--staged").returncode == 0
    assert json.loads(_git(repo, "show", f":{BASELINE}")) == {}
    _git(repo, "rm", "-qf", BASELINE)
    _git(repo, "commit", "-qm", "drop baseline")
    result = _check(repo, "--base", base)
    assert result.returncode == 1
    assert "deleted; it must stay once introduced" in result.stderr


def test_introducing_range_keeps_a_rename_allowance(tmp_path):
    repo = tmp_path
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    _write(repo, "app/legacy.py", 30_000)
    _git(repo, "commit", "-qm", "before the cap")
    base = _git(repo, "rev-parse", "HEAD").strip()
    _git(repo, "mv", "app/legacy.py", "app/moved.py")
    (repo / BASELINE).parent.mkdir(parents=True, exist_ok=True)
    (repo / BASELINE).write_text(json.dumps({"app/moved.py": 30_000}))
    _git(repo, "add", BASELINE)
    assert _check(repo, "--staged").returncode == 0
    _git(repo, "commit", "-qm", "introduce the cap")
    assert _check(repo, "--base", base).returncode == 0


def test_a_tree_without_a_baseline_does_not_get_one(tmp_path):
    repo = tmp_path
    _git(repo, "init", "-q")
    _write(repo, "app/ok.py", 10)
    assert _check(repo, "--staged").returncode == 0
    assert not (repo / BASELINE).exists()


def test_range_checks_regrowth_against_the_tip_entry(tmp_path):
    repo = _repo(tmp_path, {"legacy.md": 30_000})
    for size in (29_000, 29_400):
        _write(repo, "legacy.md", size)
        assert _check(repo, "--staged").returncode == 0
        _git(repo, "commit", "-qm", "resize")
    assert _check(repo, "--base", "HEAD~2").returncode == 0

    _write(repo, "legacy.md", 29_501)
    _git(repo, "commit", "-qm", "exceed the tip entry by 501")
    assert _check(repo, "--base", "HEAD~3").returncode == 1

    (repo / BASELINE).write_text(json.dumps({"legacy.md": 29_501}))
    _git(repo, "add", BASELINE)
    _git(repo, "commit", "-qm", "record the final size")
    assert _check(repo, "--base", "HEAD~4").returncode == 0
    assert _check(repo, "--base", "HEAD^").returncode == 1


def test_first_baseline_requires_the_measured_size(tmp_path):
    repo = _repo(tmp_path, {})
    _git(repo, "rm", BASELINE)
    _git(repo, "commit", "-qm", "before the cap")
    _write(repo, "legacy.md", 30_000)
    (repo / BASELINE).parent.mkdir(parents=True, exist_ok=True)
    (repo / BASELINE).write_text(json.dumps({"legacy.md": 29_900}))
    _git(repo, "add", BASELINE)
    assert _check(repo, "--staged").returncode == 1
    _git(repo, "commit", "-qm", "understate the initial size")
    assert _check(repo, "--base", "HEAD^").returncode == 1
