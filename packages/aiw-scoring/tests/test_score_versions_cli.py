"""The score_versions script and the local-path session selection. Synthetic data only."""

import importlib
import json
import shutil
import sys
import zipfile
from pathlib import Path

import pytest
from rerun_fixture import RUN, SESSIONS
from score_versions_fixture import change_config, lab_shaped, manifest, scored

from aiw_scoring import score_versions_build
from aiw_scoring.archive import SnapshotError
from aiw_scoring.hashes import digest
from aiw_scoring.score_versions_select import sessions_to_score

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
script = importlib.import_module("score_versions")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        return scored(tmp_path_factory.mktemp("built"), patch)


@pytest.fixture
def run(built, tmp_path, monkeypatch):
    root, saved, package = built
    shutil.copytree(root, tmp_path / "runs")
    shutil.copytree(saved, tmp_path / "saved")
    # The fixture sheets are invented; the script checks against their package pins.
    monkeypatch.setattr(script, "package_draft13", lambda: package)
    return tmp_path / "runs", tmp_path / "saved"


def call(argv, capsys):
    code = script.main([str(value) for value in argv])
    out, err = capsys.readouterr()
    assert err == ""
    return code, out, json.loads(out)


def build_args(run, out, *extra):
    root, saved = run
    return [
        "build",
        "--version-label",
        "recovery_day_v1",
        "--saved",
        saved,
        "--runs-root",
        root,
        "--family-id",
        "family-1",
        "--engine-sha",
        "0123456789ab",
        "--out",
        out,
        *extra,
    ]


def test_build_prints_counts_names_and_sha256_only(run, tmp_path, capsys):
    change_config(*run, lab_shaped)
    path = tmp_path / "manifest.json"
    manifest(run[0], path)
    out = tmp_path / "chunks"
    argv = build_args(run, out, "--order-rule", "cohort_rotation", "--manifest", path)
    code, text, result = call(argv, capsys)
    raw = (out / "chunk-001.json").read_bytes()
    assert code == 0
    assert result == dict(
        sessions=3,
        chunks=[dict(name="chunk-001.json", sessions=3, bytes=len(raw), sha256=digest(raw))],
    )
    assert not any(sid in text for sid in SESSIONS) and RUN not in text
    bundle = json.loads(raw)
    assert {entry["order_rule"] for entry in bundle["sessions"]} == {"cohort_rotation"}
    assert bundle["pins"]["engine_sha"] == "0123456789ab"


def test_build_refusals_print_a_code_and_write_nothing(run, tmp_path, capsys):
    out = tmp_path / "chunks"
    argv = build_args(run, out, "--order-rule", "cohort_rotation")
    assert call(argv, capsys)[::2] == (1, {"refusal": "score_versions_order_rule_invalid"})
    argv = build_args(run, out, "--order-rule", "hash")
    argv[argv.index("--engine-sha") + 1] = "ABCDEF0"
    assert call(argv, capsys)[::2] == (1, {"refusal": "score_versions_engine_sha_invalid"})
    (run[1] / "derived" / SESSIONS[0] / "diligence.r1.json").unlink()
    argv = build_args(run, out, "--order-rule", "hash")
    assert call(argv, capsys)[::2] == (1, {"refusal": "score_versions_file_missing"})
    assert not out.exists()


# Synthetic participant, prompt and answer text.
LEAKS = ("ada.lovelace@example.com", "You are the judge for delegation", "I emailed the CFO")


def test_argument_errors_print_a_fixed_code_and_no_values(run, tmp_path, capsys):
    out = tmp_path / "chunks"
    invalid = dict(refusal="score_versions_arguments_invalid")
    base = [str(v) for v in build_args(run, out, "--order-rule", "hash")]
    flag = base.index("--engine-sha")
    label = base.index("--version-label")
    cases = [
        [*base[:label], *base[label + 2 :]],
        [*base[:flag], *base[flag + 2 :]],
        build_args(run, out, "--order-rule", LEAKS[0]),
        [*base, "--note", LEAKS[1]],
        [*base, LEAKS[2]],
        [LEAKS[0], "--out", LEAKS[1]],
        ["select", "--snapshot", LEAKS[2], "--out", tmp_path / "s.json"],
    ]
    for argv in cases:
        assert call(argv, capsys)[::2] == (2, invalid)
    assert not out.exists() and not (tmp_path / "s.json").exists()


def test_an_unexpected_error_prints_a_hash_and_never_its_text(run, tmp_path, capsys, monkeypatch):
    def fail(*args, **kwargs):
        raise ValueError(f"{SESSIONS[0]}: {LEAKS[2]}")

    monkeypatch.setattr(script, "build", fail)
    code, text, result = call(build_args(run, tmp_path / "chunks", "--order-rule", "hash"), capsys)
    expected = digest(f"ValueError\0{SESSIONS[0]}: {LEAKS[2]}".encode())
    assert (code, result) == (1, dict(refusal=expected))
    assert SESSIONS[0] not in text and LEAKS[2] not in text
    monkeypatch.setattr(script, "build", lambda *a, **k: (_ for _ in ()).throw(ValueError("ada")))
    assert call(build_args(run, tmp_path / "c2", "--order-rule", "hash"), capsys)[2] == dict(
        refusal=digest(b"ValueError\0ada")
    )


def test_build_refuses_an_existing_output_folder(run, tmp_path, capsys):
    out = tmp_path / "chunks"
    out.mkdir()
    argv = build_args(run, out, "--order-rule", "hash")
    assert call(argv, capsys)[::2] == (1, {"refusal": "score_versions_output_exists"})
    assert list(out.iterdir()) == []


def score_preview(snapshot_dir):
    """Add a score row for the preview session sp1 and re-pin the derived archive."""
    path, scores = snapshot_dir / "derived.zip", "records/scores.jsonl"
    with zipfile.ZipFile(path) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    members[scores] += json.dumps({"session_id": "sp1"}).encode() + b"\n"
    manifest = json.loads(members["manifest.json"])
    manifest["files"][scores]["sha256"] = digest(members[scores])
    members["manifest.json"] = json.dumps(manifest).encode()
    with zipfile.ZipFile(path, "w") as archive:
        for name, body in members.items():
            archive.writestr(name, body)
    pins = json.loads((snapshot_dir / "sha256.json").read_text())
    pins["sha256"]["derived.zip"] = digest(path.read_bytes())
    (snapshot_dir / "sha256.json").write_text(json.dumps(pins))


def test_sessions_to_score_keeps_scored_non_preview_sessions_not_imported(snapshot_dir):
    # sa1 and sa2 are scored; sb1 has no score row; sp1 is a scored preview.
    score_preview(snapshot_dir)
    assert sessions_to_score(snapshot_dir, []) == ["sa1", "sa2"]
    assert sessions_to_score(snapshot_dir, {"sa1", "elsewhere"}) == ["sa2"]
    assert sessions_to_score(snapshot_dir, ["sa1", "sa2"]) == []
    with pytest.raises(ValueError, match="^score_versions_imported_invalid$"):
        sessions_to_score(snapshot_dir, [None])


def test_sessions_to_score_verifies_the_snapshot(snapshot_dir):
    with zipfile.ZipFile(snapshot_dir / "derived.zip", "a") as archive:
        archive.writestr("extra.txt", "x")
    with pytest.raises(SnapshotError):
        sessions_to_score(snapshot_dir, [])


def test_select_writes_the_session_list_and_prints_counts_only(run, snapshot_dir, tmp_path, capsys):
    chunks = tmp_path / "chunks"
    assert call(build_args(run, chunks, "--order-rule", "hash"), capsys)[0] == 0
    out = tmp_path / "sessions.json"
    argv = ["select", "--snapshot", snapshot_dir, "--imported", chunks / "chunk-001.json"]
    code, text, result = call([*argv, "--out", out], capsys)
    raw = out.read_bytes()
    assert code == 0 and raw == b'["sa1","sa2"]\n'
    assert result == dict(imported=3, sessions=2, sha256=digest(raw))
    assert "sa1" not in text and not any(sid in text for sid in SESSIONS)
    assert call([*argv, "--out", out], capsys)[::2] == (
        1,
        {"refusal": "score_versions_output_exists"},
    )
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    assert call([*argv, "--out", tmp_path / "repo" / "s.json"], capsys)[::2] == (
        1,
        {"refusal": "score_versions_output_in_git"},
    )
    assert call(["select", "--snapshot", snapshot_dir, "--out", tmp_path / "s3.json"], capsys)[
        ::2
    ] == (2, {"refusal": "score_versions_arguments_invalid"})
    with zipfile.ZipFile(snapshot_dir / "raw.zip", "a") as archive:
        archive.writestr("extra.txt", "x")
    assert call([*argv, "--out", tmp_path / "s2.json"], capsys)[::2] == (
        1,
        {"refusal": "score_versions_snapshot_invalid"},
    )
    assert not (tmp_path / "s2.json").exists() and not (tmp_path / "s3.json").exists()


def test_a_failed_select_write_leaves_nothing(run, snapshot_dir, tmp_path, capsys, monkeypatch):
    chunks = tmp_path / "chunks"
    assert call(build_args(run, chunks, "--order-rule", "hash"), capsys)[0] == 0
    parent = tmp_path / "out"
    parent.mkdir()
    argv = ["select", "--snapshot", snapshot_dir, "--imported", chunks / "chunk-001.json"]
    for name in ("link", "fdopen"):
        failure = OSError(f"synthetic {name} failure")
        monkeypatch.setattr(
            score_versions_build.os, name, lambda *a, f=failure: (_ for _ in ()).throw(f)
        )
        code, text, _ = call([*argv, "--out", parent / "sessions.json"], capsys)
        assert code == 1 and "synthetic" not in text
        assert list(parent.iterdir()) == []
        monkeypatch.undo()
