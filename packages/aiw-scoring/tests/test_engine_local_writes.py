"""engine_local_run write order, resume, fatal stops and the recovery pass, on synthetic
snapshot sessions and stub judges. A run that fails or stops early is never buildable."""

import json
import zipfile

import pytest
from local_run_fixture import (
    RUBRIC,
    RUN,
    SESSIONS,
    Failing,
    contents,
    hash_build,
    journal,
    make_world,
    run,
    saved_and_built,
    stubs,
)
from test_engine_packet import A1, A2, B1
from test_engine_score import Fatal, Stub

from aiw_scoring import engine_rerun_run, engine_score
from aiw_scoring.engine_local_run import plan_local
from aiw_scoring.engine_rerun import RerunRefusal
from aiw_scoring.engine_runner import Response
from aiw_scoring.engine_saved import score_run
from aiw_scoring.hashes import digest
from aiw_scoring.rubric import DIMENSIONS
from aiw_scoring.score_versions_chunks import ScoreVersionRefusal


@pytest.fixture
def world(tmp_path, monkeypatch):
    return make_world(tmp_path, monkeypatch)


def test_a_failed_wire_conversion_leaves_no_derived_cells_and_resume_completes(
    world, tmp_path, monkeypatch
):
    runs, snapshot = world
    real, converted = engine_rerun_run.question_ids, []

    def convert(*args, **options):
        converted.append(args[0])
        if len(converted) == 4:
            raise ValueError("synthetic")
        return real(*args, **options)

    monkeypatch.setattr(engine_rerun_run, "question_ids", convert)
    code, counts = run(plan_local(runs, snapshot, [A1]), stubs())
    assert (code, counts["code_errors"]) == (3, 1)
    out = runs / RUN
    assert len(list((out / "answers" / A1).iterdir())) == 3
    # No derived/<sid> and no staging folder: the derived cells come last.
    assert list((out / "derived").iterdir()) == []
    assert [row["result"] for row in journal(runs)] == ["code_error"]
    with pytest.raises(FileNotFoundError):
        score_run(runs, RUN, tmp_path / "saved", RUBRIC)
    with pytest.raises(ScoreVersionRefusal, match="^score_versions_file_missing$"):
        hash_build(tmp_path / "saved", runs)
    monkeypatch.setattr(engine_rerun_run, "question_ids", real)
    code, counts = run(plan_local(runs, snapshot, [A1]), stubs(), resume=True)
    assert (code, counts["accepted"]) == (0, 1)
    assert len(saved_and_built(tmp_path, runs, "resumed")) == 1


def test_a_failed_call_row_write_leaves_no_derived_cells(world, monkeypatch):
    runs, snapshot = world
    real = engine_rerun_run.Journal.write

    def write(self, sid, row, recovery):
        if row["result"] == "accepted":
            raise OSError("synthetic")
        real(self, sid, row, recovery)

    monkeypatch.setattr(engine_rerun_run.Journal, "write", write)
    with pytest.raises(OSError):
        run(plan_local(runs, snapshot, [A1]), stubs())
    assert len(list((runs / RUN / "answers" / A1).iterdir())) == 4
    assert list((runs / RUN / "derived").iterdir()) == []


def test_a_failed_resume_deletes_the_earlier_files_of_a_pending_session(world, tmp_path):
    runs, snapshot = world
    assert run(plan_local(runs, snapshot, SESSIONS), stubs())[0] == 0
    saved = tmp_path / "saved-before"
    score_run(runs, RUN, saved, RUBRIC)
    assert len(hash_build(saved, runs)) == 1
    # Without call rows every session is pending again.
    (runs / RUN / "calls.jsonl").write_bytes(b"")
    code, counts = run(plan_local(runs, snapshot, SESSIONS), stubs(broken={B1}), resume=True)
    assert code == 2 and (counts["skipped"], counts["accepted"], counts["failed"]) == (0, 2, 1)
    assert not (runs / RUN / "answers" / B1).exists()
    assert not (runs / RUN / "derived" / B1).exists()
    with pytest.raises(FileNotFoundError):
        score_run(runs, RUN, tmp_path / "saved", RUBRIC)
    # The output saved before the resume names cells the run no longer holds.
    with pytest.raises(ScoreVersionRefusal, match="^score_versions_run_cell_mismatch$"):
        hash_build(saved, runs)


def test_a_resume_deletes_the_staging_folder_that_a_kill_left(world, tmp_path):
    runs, snapshot = world
    assert run(plan_local(runs, snapshot, [A1, A2]), stubs())[0] == 0
    saved = tmp_path / "saved-before"
    score_run(runs, RUN, saved, RUBRIC)
    out = runs / RUN
    # The state of a kill after the call rows and before the rename.
    (out / "derived" / A2).rename(out / "derived" / f".{A2}.staging")
    with pytest.raises(FileNotFoundError):
        score_run(runs, RUN, tmp_path / "saved-killed", RUBRIC)
    with pytest.raises(ScoreVersionRefusal, match="^score_versions_run_cell_mismatch$"):
        hash_build(saved, runs)
    calls = []
    code, _ = run(plan_local(runs, snapshot, [A1, A2]), stubs(calls=calls), resume=True)
    assert (code, calls) == (0, [A2])
    assert sorted(path.name for path in (out / "derived").iterdir()) == [A1, A2]
    assert len(saved_and_built(tmp_path, runs, "resumed")) == 1


def test_a_resume_refuses_a_changed_runs_root_file(world):
    runs, snapshot = world
    assert run(plan_local(runs, snapshot, [A1]), stubs())[0] == 0
    index = runs / "index.csv"
    index.write_bytes(index.read_bytes() + b"\n")
    calls = []
    with pytest.raises(RerunRefusal, match="^engine_local_root_changed$"):
        run(plan_local(runs, snapshot, [A1]), stubs(calls=calls), resume=True)
    assert calls == []


def test_a_resume_against_other_snapshot_archive_bytes_is_refused(world):
    runs, snapshot = world
    assert run(plan_local(runs, snapshot, [A1]), stubs())[0] == 0
    # The same members, compressed: other derived.zip bytes, pinned again in sha256.json.
    path = snapshot / "derived.zip"
    with zipfile.ZipFile(path) as archive:
        members = [(info, archive.read(info)) for info in archive.infolist()]
    with zipfile.ZipFile(path, "w") as archive:
        for info, body in members:
            archive.writestr(info, body, compress_type=zipfile.ZIP_DEFLATED)
    pins = json.loads((snapshot / "sha256.json").read_text())
    pins["sha256"]["derived.zip"] = digest(path.read_bytes())
    (snapshot / "sha256.json").write_text(json.dumps(pins))
    calls = []
    with pytest.raises(RerunRefusal, match="^engine_rerun_resume_config_changed$"):
        run(plan_local(runs, snapshot, [A1]), stubs(calls=calls), resume=True)
    assert calls == []


@pytest.mark.parametrize("kind", ["answers", "derived", "row"])
@pytest.mark.parametrize("dim", DIMENSIONS)
def test_a_resume_scores_a_session_again_when_one_cell_is_incomplete(world, dim, kind):
    runs, snapshot = world
    assert run(plan_local(runs, snapshot, [A1, A2]), stubs())[0] == 0
    out = runs / RUN
    if kind == "row":
        rows = [row for row in journal(runs) if (row["session"], row["dimension"]) != (A2, dim)]
        (out / "calls.jsonl").write_bytes(b"".join(json.dumps(r).encode() + b"\n" for r in rows))
    else:
        (out / kind / A2 / f"{dim}.r1.json").unlink()
    calls = []
    code, counts = run(plan_local(runs, snapshot, [A1, A2]), stubs(calls=calls), resume=True)
    assert (code, counts["skipped"], counts["accepted"], calls) == (0, 1, 1, [A2])
    for folder in ("answers", "derived"):
        assert sorted(path.name for path in (out / folder / A2).iterdir()) == sorted(
            f"{name}.r1.json" for name in DIMENSIONS
        )


def test_a_fatal_reply_stops_the_run_with_exit_2_and_no_later_call(world):
    runs, snapshot = world
    fatal, later = Fatal(Response(401)), []

    def transport_for(sid):
        later.append(Stub(contents()))
        return fatal if sid == SESSIONS[0] else later[-1]

    code, counts = run(plan_local(runs, snapshot, SESSIONS), transport_for, max_workers=1)
    assert (code, counts["stop_reason"], fatal.calls) == (2, "authentication_failed", 1)
    assert (counts["accepted"], counts["cancelled"], counts["failed"]) == (0, 3, 0)
    assert [stub.bodies for stub in later[1:]] == [[], []]
    assert not (runs / RUN / "derived").exists()


def test_a_scored_context_that_differs_from_the_plan_is_a_code_error(world, monkeypatch):
    runs, snapshot = world
    plan = plan_local(runs, snapshot, [A1])
    real = engine_score.build_context

    def build(*args, **options):
        # The same packet; only the context differs (packet_ids in reverse order).
        context = real(*args, **options)
        return dict(context, packet_ids=context["packet_ids"][::-1])

    monkeypatch.setattr(engine_score, "build_context", build)
    code, counts = run(plan, stubs())
    assert (code, counts["code_errors"]) == (3, 1)
    assert not (runs / RUN / "answers").exists() and not (runs / RUN / "derived").exists()


def test_a_failure_without_budget_left_skips_the_recovery_pass(world):
    runs, snapshot = world
    made = []

    def transport_for(sid):
        made.append(Failing(400) if sid == B1 else Stub(contents()))
        return made[-1]

    code, counts = run(plan_local(runs, snapshot, SESSIONS), transport_for)
    # HTTP 400 is not retried and ends the cell budget: the session is not tried again.
    assert code == 2 and (counts["accepted"], counts["failed"], counts["recovered"]) == (2, 1, 0)
    assert len(made) == 3 and not any(row.get("recovery") for row in journal(runs))
