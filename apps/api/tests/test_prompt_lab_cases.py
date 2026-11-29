import hashlib
from pathlib import Path

import pytest

from scripts.prompt_lab.cases import Case, load_cases, resolve_input
from scripts.prompt_lab.errors import LabError


def case(**changes):
    return Case.model_validate(
        dict(
            id="synthetic",
            agent="assistant",
            origin="hand_written",
            input={"export": "missing.zip", "pid": "P01", "task": 1, "turn": 1},
        )
        | changes
    )


def test_case_validation_rejects_unknown_ops_and_duplicate_ids(tmp_path):
    path = tmp_path / "cases.yaml"
    path.write_text(
        "- id: x\n  agent: assistant\n  origin: real\n  input: {export: missing, pid: P01, task: 1, turn: 1}\n"
        "  expect:\n    assertions: [{path: moves, op: matches, value: x}]\n"
    )
    with pytest.raises(LabError, match="case_validation_error"):
        load_cases(path)
    path.write_text("\n".join(["- " + case().model_dump_json()] * 2))
    with pytest.raises(LabError, match="duplicate_case_id"):
        load_cases(path)
    with pytest.raises(ValueError):
        Case.model_validate({**case().model_dump(), "id": "../escape"})


def test_input_resolution_checks_hash_and_missing_files(tmp_path):
    path = tmp_path / "export.json"
    path.write_text("synthetic")
    selected = case()
    selected.input.update(export=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    assert resolve_input(selected) == path
    selected.input["sha256"] = "0" * 64
    with pytest.raises(LabError, match="input_checksum_mismatch") as error:
        resolve_input(selected)
    assert error.value.status == "unavailable"
    selected.input["export"] = str(tmp_path / "absent")
    with pytest.raises(LabError, match="input_missing"):
        resolve_input(selected)
    assert Path(selected.input["export"]).is_absolute()


def test_relative_input_requires_an_explicit_root(monkeypatch, tmp_path):
    monkeypatch.delenv("AIW_PROMPT_LAB_INPUT_ROOT", raising=False)
    with pytest.raises(LabError, match="input_root_missing") as error:
        resolve_input(case())
    assert "AIW_PROMPT_LAB_INPUT_ROOT" in error.value.detail

    (tmp_path / "missing.zip").write_bytes(b"synthetic")
    monkeypatch.setenv("AIW_PROMPT_LAB_INPUT_ROOT", str(tmp_path))
    assert resolve_input(case()) == tmp_path / "missing.zip"
