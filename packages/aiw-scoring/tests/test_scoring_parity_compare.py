"""scoring_parity_compare: counts and sha256 values per kind; never file contents."""

import importlib
import json
from pathlib import Path

import pytest

SID = "00000000-0000-4000-8000-000000000001"
SECRET = "synthetic participant words"


@pytest.fixture
def compare(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    return importlib.import_module("scoring_parity_compare")


def write(root, relative, value):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = value if isinstance(value, str) else json.dumps(value)
    path.write_text(raw)


def run_folder(root, level=2, note=SECRET, nonce="n1", call_ms=5.0, receipt="r1"):
    write(root, "config.json", dict(scorer="draft_13", receipt=receipt))
    for dim in ("description", "delegation"):
        cell = dict(level=level, lower_bound=False, raw_answer=dict(note=note), score=1)
        write(root, f"derived/{SID}/{dim}.r1.json", cell)
    write(root, f"answers/{SID}/description.r1.json", dict(note=note))
    rows = [
        dict(session=SID, dimension="description", nonce=nonce, call_ms=call_ms, result=r)
        for r in ("invalid", "accepted")
    ]
    write(root, "calls.jsonl", "".join(json.dumps(row) + "\n" for row in rows))
    return root


def run(compare, capsys, left, right):
    code = compare.main([str(left), str(right)])
    out = capsys.readouterr().out
    return code, [json.loads(line) for line in out.splitlines()], out


def summary(lines):
    return {line["kind"]: line for line in lines if "status" not in line}


def test_equal_folders_ignore_nonce_and_call_time(compare, capsys, tmp_path):
    left = run_folder(tmp_path / "left")
    right = run_folder(tmp_path / "right", nonce="n2", call_ms=9.5)

    code, lines, out = run(compare, capsys, left, right)

    assert code == 0
    assert all("status" not in line for line in lines)
    kinds = summary(lines)
    assert [kinds[k]["equal"] for k in compare.KINDS] == [2, 2, 1, 1, 1]
    assert all(row["left_sha256"] == row["right_sha256"] for row in kinds.values())
    assert SECRET not in out


def test_a_changed_answer_differs_as_a_cell_but_not_as_a_level(compare, capsys, tmp_path):
    left = run_folder(tmp_path / "left")
    right = run_folder(tmp_path / "right", note="other synthetic words", receipt="r2")

    code, lines, out = run(compare, capsys, left, right)

    assert code == 1
    kinds = summary(lines)
    assert (kinds["cells"]["different"], kinds["levels"]["equal"]) == (2, 2)
    assert (kinds["receipts"]["different"], kinds["other"]["different"]) == (1, 1)
    items = [line for line in lines if line.get("status") == "different"]
    cell = next(line for line in items if line["kind"] == "cells")
    assert {key for key in cell} == {
        "kind",
        "status",
        "folder",
        "session",
        "dimension",
        "repeat",
        "left_sha256",
        "right_sha256",
    }
    assert cell["session"] == SID
    assert SECRET not in out and "other synthetic" not in out


def test_level_change_and_one_sided_files_are_counted(compare, capsys, tmp_path):
    left = run_folder(tmp_path / "left")
    right = run_folder(tmp_path / "right", level=3)
    write(right, "notes/free-text name.txt", SECRET)

    code, lines, out = run(compare, capsys, left, right)

    assert code == 1
    kinds = summary(lines)
    assert kinds["levels"]["different"] == 2
    assert kinds["other"]["right_only"] == 1
    extra = next(line for line in lines if line.get("status") == "right_only")
    assert set(extra) == {"kind", "status", "path_sha256", "left_sha256", "right_sha256"}
    assert "free-text" not in out and SECRET not in out


@pytest.mark.parametrize(
    ("setup", "code"),
    [
        (lambda root: None, "parity_folder_missing"),
        (
            lambda root: write(root, f"derived/{SID}/description.r1.json", "not json"),
            "parity_cell_not_json",
        ),
        (lambda root: write(root, "calls.jsonl", "[1]\n"), "parity_calls_row_not_object"),
    ],
)
def test_unreadable_input_is_refused_with_a_code(compare, capsys, tmp_path, setup, code):
    left = run_folder(tmp_path / "left")
    right = tmp_path / "right"
    setup(right)

    exit_code, lines, _ = run(compare, capsys, left, right)

    assert (exit_code, lines) == (2, [dict(refusal=code)])
