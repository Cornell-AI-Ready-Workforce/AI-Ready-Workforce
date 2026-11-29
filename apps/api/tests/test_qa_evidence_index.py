import importlib.util
import json
from datetime import date
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = ROOT / "apps" / "api" / "scripts" / "build_qa_evidence_index.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("build_qa_evidence_index", SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_builds_markdown_and_json_indexes_with_file_sizes_and_note_results(
    tmp_path, monkeypatch
):
    module = _load_script()
    evidence_dir = tmp_path / "candidate-e2e-rc3"
    evidence_dir.mkdir()
    notes = (
        "# C1 notes\n"
        "PASS. Candidate submit returned one score job.\n"
        "Context only.\n"
        "FAIL — feedback route did not recover.\n"
        "Controlled recipient: tester@example.test\n"
        f"Commit: {'a1' * 20}\n"
        f"- Commit: `{'b2' * 20}`\n"
        f"content_sha256: {'c3' * 32}\n"
    )
    (evidence_dir / "notes.md").write_text(notes, encoding="utf-8")
    screenshot = b"synthetic-png-bytes\x00\x01"
    (evidence_dir / "01-submit.png").write_bytes(screenshot)
    monkeypatch.setattr(module, "_git_commit_sha", lambda: "1" * 40)
    monkeypatch.setattr(module, "_build_date", lambda: date(2026, 8, 13))

    result = module.main(
        [
            str(evidence_dir),
            "--tester",
            "QA Operator",
            "--environment",
            "E1 local production-style",
            "--charter",
            "C1 candidate happy path",
        ]
    )

    assert result == 0
    payload = json.loads((evidence_dir / "index.json").read_text(encoding="utf-8"))
    assert payload == {
        "charter": "C1 candidate happy path",
        "run_name": "candidate-e2e-rc3",
        "commit_sha": "1" * 40,
        "date": "2026-08-13",
        "tester": "QA Operator",
        "environment": "E1 local production-style",
        "results": [
            {
                "line": 2,
                "status": "PASS",
                "text": "PASS. Candidate submit returned one score job.",
            },
            {
                "line": 4,
                "status": "FAIL",
                "text": "FAIL — feedback route did not recover.",
            },
        ],
        "files": [
            {
                "path": "01-submit.png",
                "size_bytes": len(screenshot),
            },
            {
                "path": "notes.md",
                "size_bytes": len(notes.encode()),
            },
        ],
    }
    markdown = (evidence_dir / "index.md").read_text(encoding="utf-8")
    assert "# QA evidence index: candidate-e2e-rc3" in markdown
    assert "- Charter: C1 candidate happy path" in markdown
    assert "- Commit: `1111111111111111111111111111111111111111`" in markdown
    assert "| `01-submit.png` | 21 |" in markdown
    assert "- PASS (notes.md:2): PASS. Candidate submit returned one score job." in markdown
    assert "SECRETS SCAN: PASS" in markdown


@pytest.mark.parametrize(
    ("content", "secret"),
    [
        ("Authorization: Bearer live-token-value", "live-token-value"),
        # JWT-shaped synthetic fixture, joined at runtime so the literal
        # never matches secret scanners in the committed source.
        (
            ".".join(["eyJhbGciOiJIUzI1NiJ9", "eyJzdWIiOiJjYW5kaWRhdGUifQ", "signaturebytes"]),
            "eyJhbGciOiJIUzI1NiJ9",
        ),
        ("0123456789abcdef0123456789abcdef", "0123456789abcdef0123456789abcdef"),
        ("a1" * 20, "a1" * 20),
        ("token: " + "b2" * 32, "b2" * 32),
        (f"Commit: {'a1' * 20} Bearer live-token-value", "live-token-value"),
        (f"content_sha256: {'c3' * 32}\ntoken: {'b2' * 32}", "b2" * 32),
    ],
)
def test_refuses_secret_content_without_printing_the_secret(
    tmp_path, monkeypatch, capsys, content, secret
):
    module = _load_script()
    evidence_dir = tmp_path / "unsafe-run"
    evidence_dir.mkdir()
    (evidence_dir / "capture.txt").write_text(content, encoding="utf-8")
    monkeypatch.setattr(module, "_git_commit_sha", lambda: "2" * 40)

    result = module.main(
        [
            str(evidence_dir),
            "--tester",
            "QA Operator",
            "--environment",
            "E0",
        ]
    )

    captured = capsys.readouterr()
    assert result != 0
    assert "SECRETS SCAN: REFUSED" in captured.err
    assert "capture.txt" in captured.err
    assert secret not in captured.err
    assert not (evidence_dir / "index.json").exists()
    assert not (evidence_dir / "index.md").exists()
