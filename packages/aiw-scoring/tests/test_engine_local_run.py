"""The local 4-dimension driver, then engine_score_saved, then score_versions build --order-rule
hash. Synthetic snapshot sessions, the shipped draft 13 package and a stub judge; no network."""

import csv
import importlib
import io
import json
import sys
import zipfile
from pathlib import Path
from uuid import UUID

import pytest
from draft7_fixture import mark
from local_run_fixture import (
    ROUTE,
    RUBRIC,
    RUN,
    SESSIONS,
    Broken,
    Failing,
    asked,
    contents,
    journal,
    make_world,
    run,
    saved_and_built,
    stubs,
)
from test_engine_packet import A1, A2, B1
from test_engine_score import Stub, answers, snapshot_rows

from aiw_scoring import engine_local_run, engine_score
from aiw_scoring.engine_local_run import MODEL, plan_local, run_local
from aiw_scoring.engine_rerun import RerunRefusal
from aiw_scoring.engine_runner import Response
from aiw_scoring.engine_saved import score_run
from aiw_scoring.engine_score import session_dimension_order
from aiw_scoring.hashes import digest
from aiw_scoring.rubric import DIMENSIONS
from aiw_scoring.step_scorer_prepare import ENV_NAMES

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
driver = importlib.import_module("engine_score_local")
saved_script = importlib.import_module("engine_score_saved")
versions_script = importlib.import_module("score_versions")

BASE, KEY = "https://judge.invalid/v1", "synthetic-key-0123"
# The third A2 revision of the purged snapshot has no content: its packet holds this ref.
PURGED = f"MISSING: revision {UUID(int=0x102)} content was purged"


@pytest.fixture(autouse=True)
def no_environment_credentials(monkeypatch):
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def world(tmp_path, monkeypatch):
    return make_world(tmp_path, monkeypatch)


class Marked(Stub):
    """Description answers at level 3 (test_engine_score.answers). On the purged packet the
    answer also marks the hard item des_10 cannot_assess: level 3 with lower_bound true."""

    def __init__(self):
        super().__init__(dict(contents(), description=json.dumps(answers()["description"])))
        marked = dict(answers()["description"], cannot_assess_items=[mark("des_10", PURGED)])
        reply = {"choices": [{"message": {"content": json.dumps(marked)}}]}
        self.marked = Response(200, json.dumps(reply).encode())

    def send(self, body):
        reply = super().send(body)
        name = json.loads(body)["response_format"]["json_schema"]["name"]
        return self.marked if name == "description_steps" and PURGED.encode() in body else reply


def test_driver_then_saved_then_hash_build_accepts_the_chunks(tmp_path, monkeypatch, capsys):
    rows = snapshot_rows()
    rows[A2]["artifact_revisions"][2]["content"] = None
    runs, snapshot = make_world(tmp_path, monkeypatch, rows)
    seen, real = {}, engine_local_run.summary

    def summary(rerun, sessions, pending, results, rows):
        seen.update(results)
        return real(rerun, sessions, pending, results, rows)

    monkeypatch.setattr(engine_local_run, "summary", summary)
    paths = []
    monkeypatch.setattr(driver, "credentials", lambda path: paths.append(path) or (BASE, KEY))
    routes = []
    monkeypatch.setattr(driver, "preflight", lambda base, key, model: routes.append(model))
    monkeypatch.setattr(driver, "LiteLLMTransport", lambda base, key, checked: Marked())
    options, real_run = {}, driver.run_local
    monkeypatch.setattr(driver, "run_local", lambda *a, **k: options.update(k) or real_run(*a, **k))
    listing = tmp_path / "select.json"
    listing.write_text(json.dumps(SESSIONS) + "\n")
    argv = ["--runs-root", runs, "--run-name", RUN, "--snapshot", snapshot, "--sessions", listing]
    code = driver.main([str(value) for value in [*argv, "--env-file", tmp_path / "judge"]])
    out = capsys.readouterr().out
    assert code == 0 and routes == [MODEL] and options["max_workers"] == 128
    assert paths == [tmp_path / "judge"]
    assert BASE not in out and KEY not in out
    lines = [json.loads(line) for line in out.splitlines()]
    assert lines[0] == dict(sessions=3)
    assert lines[-1]["accepted"] == 3 and lines[-1]["failed"] == lines[-1]["code_errors"] == 0
    config = json.loads((runs / RUN / "config.json").read_bytes())
    assert config["dry_run"] is False and "source" not in config
    assert config["sessions"] == SESSIONS and config["tasks"] == {A1: 1, A2: 2, B1: 1}
    assert config["rerun_dimensions"] == list(DIMENSIONS) and config["order_rule"] == "hash"
    orders = {sid: list(session_dimension_order(sid)) for sid in SESSIONS}
    assert config["dimension_orders"] == orders
    assert (config["model"], config["reasoning_effort"]) == (MODEL, "high")
    assert config["base_url_sha256"] == digest(BASE.encode())
    for name in ("index.csv", "facts/facts-sheet-v1-task1.json", "facts/facts-sheet-v1-task2.json"):
        assert (runs / name).is_file()

    saved, chunks = tmp_path / "saved", tmp_path / "chunks"
    args = ["--runs-root", runs, "--source-run", RUN, "--rubric", RUBRIC, "--destination", saved]
    assert saved_script.main([str(value) for value in args]) == 0
    args = ["build", "--version-label", "recovery_day_v1", "--saved", saved,
            "--runs-root", runs, "--order-rule", "hash"]
    args += ["--engine-sha", "0123456789ab", "--family-id", "family-1", "--out", chunks]
    capsys.readouterr()
    assert versions_script.main([str(value) for value in args]) == 0
    assert json.loads(capsys.readouterr().out)["sessions"] == 3
    bundle = json.loads((chunks / "chunk-001.json").read_bytes())
    assert bundle["lab_run_id"] == RUN and bundle["pins"]["model_route"] == MODEL
    entries = {entry["session_id"]: entry for entry in bundle["sessions"]}
    assert sorted(entries) == SESSIONS
    for sid, entry in entries.items():
        assert entry["order_rule"] == "hash" and entry["dimension_order"] == orders[sid]
        assert entry["packet_sha256"] == config["sha256"]["packets"][sid]["packet.md"]
        # The saved path gives the levels the live engine derived for the same answers.
        for dim in DIMENSIONS:
            got = entries[sid]["dimensions"][dim]
            assert (got["level"], got["lower_bound"]) == tuple(seen[sid].answer[dim].values())
    levels = {sid: entry["dimensions"]["description"]["level"] for sid, entry in entries.items()}
    assert levels == dict.fromkeys(SESSIONS, 3)
    bounds = {
        sid: entry["dimensions"]["description"]["lower_bound"] for sid, entry in entries.items()
    }
    assert bounds == {A1: False, A2: True, B1: False}


def test_the_script_refuses_an_unreadable_list_or_credentials_with_exit_4(world, tmp_path, capsys):
    runs, snapshot = world
    listing = tmp_path / "select.json"
    argv = ["--runs-root", runs, "--run-name", RUN, "--snapshot", snapshot, "--sessions", listing]
    argv = [str(value) for value in [*argv, "--env-file", tmp_path / "missing"]]
    listing.write_text("not json")
    assert driver.main(argv) == 4
    assert json.loads(capsys.readouterr().out) == dict(
        refusal="engine_rerun_sessions_file", error="JSONDecodeError"
    )
    listing.write_text(json.dumps([A1]))
    assert driver.main(argv) == 4
    lines = capsys.readouterr().out.splitlines()
    assert json.loads(lines[-1]) == dict(refusal="start_refused: credentials:FileNotFoundError")
    assert not runs.exists()


@pytest.mark.parametrize("name", ENV_NAMES)
def test_the_script_reads_credentials_from_the_file_only(
    world, tmp_path, monkeypatch, capsys, name
):
    runs, snapshot = world
    monkeypatch.setenv(name, "synthetic")
    paths = []
    monkeypatch.setattr(driver, "credentials", lambda path: paths.append(path) or (BASE, KEY))
    listing = tmp_path / "select.json"
    listing.write_text(json.dumps([A1]))
    argv = ["--runs-root", runs, "--run-name", RUN, "--snapshot", snapshot, "--sessions", listing]
    assert driver.main([str(value) for value in [*argv, "--env-file", tmp_path / "judge"]]) == 4
    lines = capsys.readouterr().out.splitlines()
    assert json.loads(lines[-1]) == dict(refusal="start_refused: credentials:environment_set")
    assert paths == [] and not runs.exists()


def test_a_resumed_run_with_a_changed_session_list_is_refused(world):
    runs, snapshot = world
    assert run(plan_local(runs, snapshot, [A1, A2]), stubs())[0] == 0
    config = (runs / RUN / "config.json").read_bytes()
    calls = []
    changed = plan_local(runs, snapshot, SESSIONS)
    with pytest.raises(RerunRefusal, match="^engine_rerun_resume_config_changed$"):
        run(changed, stubs(calls=calls), resume=True)
    # A new run of another list in the same runs root is refused before any write.
    with pytest.raises(RerunRefusal, match="^engine_local_root_changed$"):
        run_local(changed, "local-run-2", stubs(calls=calls), base_url_sha256=ROUTE)
    assert calls == [] and not (runs / "local-run-2").exists()
    assert (runs / RUN / "config.json").read_bytes() == config
    # The same list resumes and skips every scored session.
    code, counts = run(plan_local(runs, snapshot, [A1, A2]), stubs(calls=calls), resume=True)
    assert (code, counts["skipped"], calls) == (0, 2, [])


def test_a_partial_run_is_refused_downstream_and_resume_scores_only_the_rest(world, tmp_path):
    runs, snapshot = world
    plan = plan_local(runs, snapshot, SESSIONS)
    code, counts = run(plan, stubs(broken={B1}))
    assert code == 2 and (counts["accepted"], counts["failed"]) == (2, 1)
    assert not (runs / RUN / "derived" / B1).exists()
    with pytest.raises(FileNotFoundError):
        score_run(runs, RUN, tmp_path / "saved-partial", RUBRIC)
    assert not (tmp_path / "saved-partial").exists()
    calls = []
    code, counts = run(plan_local(runs, snapshot, SESSIONS), stubs(calls=calls), resume=True)
    assert (code, counts["skipped"], counts["accepted"], calls) == (0, 2, 1, [B1])
    bundles = saved_and_built(tmp_path, runs, "complete")
    assert sorted(entry["session_id"] for bundle in bundles for entry in bundle["sessions"]) == (
        SESSIONS
    )


def test_the_recovery_pass_scores_a_failed_session_again(world):
    runs, snapshot = world
    calls = []

    def transport_for(sid):
        calls.append(sid)
        return Broken() if calls.count(B1) == 1 and sid == B1 else Stub(contents())

    code, counts = run(plan_local(runs, snapshot, SESSIONS), transport_for)
    assert (code, counts["accepted"], counts["recovered"]) == (0, 3, 1)
    assert sorted(calls) == sorted([*SESSIONS, B1])


def test_the_recovery_pass_keeps_the_attempt_budget_of_the_failed_cell(world):
    runs, snapshot = world
    made = []

    def transport_for(sid):
        made.append(Failing(503) if sid == B1 else Stub(contents()))
        return made[-1]

    code, counts = run(plan_local(runs, snapshot, SESSIONS), transport_for)
    assert code == 2 and (counts["accepted"], counts["failed"]) == (2, 1)
    bodies = [body for item in made if isinstance(item, Failing) for body in item.bodies]
    # The run makes 4 Diligence calls (1 and 3 transport retries). The recovery pass keeps
    # that budget, so it has no retry left and makes 1 call; a new budget would make 4.
    # The recovery pass scores the session again, so Description is asked twice.
    assert (asked(bodies, "diligence"), asked(bodies, "description")) == (5, 2)


def test_a_scored_packet_that_differs_from_the_plan_is_a_code_error(world, monkeypatch):
    runs, snapshot = world
    plan = plan_local(runs, snapshot, [A1])
    real = engine_score.render_packet

    def render(*args, **options):
        packet = real(*args, **options)
        return packet._replace(text=packet.text + "\n")

    monkeypatch.setattr(engine_score, "render_packet", render)
    code, counts = run(plan, stubs())
    assert (code, counts["code_errors"]) == (3, 1)
    assert not (runs / RUN / "derived").exists()


def test_a_packet_does_not_depend_on_the_other_listed_sessions(world):
    runs, snapshot = world
    alone, listed = (
        plan_local(runs, snapshot, sessions).config["sha256"]["packets"][A2]
        for sessions in ([A2], SESSIONS)
    )
    assert alone == listed


def test_a_code_error_stops_the_run_with_exit_3_and_a_text_free_row(world):
    runs, snapshot = world

    def transport_for(sid):
        raise RuntimeError("synthetic")

    code, counts = run(plan_local(runs, snapshot, [A1]), transport_for)
    assert (code, counts["code_errors"]) == (3, 1)
    rows = journal(runs)
    assert [(row["dimension"], row["result"]) for row in rows] == [(None, "code_error")]
    assert rows[0]["errors"] == [{"field": "$code", "error": "code:RuntimeError"}]


@pytest.mark.parametrize(
    ("sessions", "code"),
    [
        ((A1,), "engine_rerun_sessions_invalid"),
        ([], "engine_rerun_sessions_invalid"),
        ([A1, A1], "engine_rerun_sessions_invalid"),
        (["not-a-session"], "engine_rerun_sessions_invalid"),
        ([A1, "00000000-0000-0000-0000-000000000009"], "engine_rerun_session_not_in_source"),
    ],
)
def test_the_session_list_must_name_scored_snapshot_sessions(world, sessions, code):
    runs, snapshot = world
    with pytest.raises(RerunRefusal, match=f"^{code}$"):
        plan_local(runs, snapshot, sessions)
    assert not runs.exists()


def test_a_session_of_a_task_without_a_facts_sheet_is_refused(world, monkeypatch):
    runs, snapshot = world
    monkeypatch.setattr(engine_local_run, "SHEETS", {1: engine_local_run.SHEETS[1]})
    with pytest.raises(RerunRefusal, match="^engine_local_task_invalid$"):
        plan_local(runs, snapshot, [A1, A2])
    assert not runs.exists()


def test_index_csv_holds_each_session_task_and_packet_columns(world):
    runs, snapshot = world
    assert run(plan_local(runs, snapshot, [A1, A2]), stubs())[0] == 0
    rows = list(csv.DictReader(io.StringIO((runs / "index.csv").read_text())))
    assert [(row["session_id"], row["task"]) for row in rows] == [(A1, "1"), (A2, "2")]
    # The removed step_scorer_prepare.prepare required session_class; code_facts reads it.
    assert list(rows[0]) == [
        "session_id",
        "task",
        "word_count",
        "ai_turns",
        "dead_turns",
        "recovered_turns",
        "ai_output",
        "ai_failure",
        "session_class",
    ]
    assert all(row["session_class"] for row in rows)


def test_each_session_is_written_with_the_facts_of_its_task(world, monkeypatch):
    runs, snapshot = world
    plan, used, real = plan_local(runs, snapshot, SESSIONS), {}, engine_local_run.write_cell

    def write_cell(spec, out, sid, dim, answer, facts, *args, **options):
        used.setdefault(sid, []).append(facts)
        return real(spec, out, sid, dim, answer, facts, *args, **options)

    # The stub answers derive alike on both tasks' facts, so the call is checked.
    monkeypatch.setattr(engine_local_run, "write_cell", write_cell)
    assert run(plan, stubs())[0] == 0
    assert plan.facts[1] != plan.facts[2]
    tasks = {A1: 1, A2: 2, B1: 1}
    assert used == {sid: [plan.facts[task]] * len(DIMENSIONS) for sid, task in tasks.items()}


def test_a_changed_snapshot_or_worker_count_is_refused(world):
    runs, snapshot = world
    plan = plan_local(runs, snapshot, [A1])
    with pytest.raises(RerunRefusal, match="^engine_rerun_max_workers_invalid$"):
        run(plan, stubs(), max_workers=0)
    with zipfile.ZipFile(snapshot / "derived.zip", "a") as archive:
        archive.writestr("extra.txt", "x")
    with pytest.raises(RerunRefusal, match="^engine_local_snapshot_invalid$"):
        plan_local(runs, snapshot, [A1])
    assert not runs.exists()
