"""The draft 13 Description re-run: sent bodies, missing packets, resume, exit codes, CLI,
requested session entries and the journal scrub."""

import importlib
import io
import json
import os
import shutil
import signal
import threading
import time
from types import SimpleNamespace

import pytest
from rerun_fixture import (
    CODE,
    MODEL,
    ROUTE,
    RUBRIC,
    RUN,
    SESSIONS,
    SOURCE,
    Judge,
    args,
    cli,
    no_route,
    packet_text,
    prepare,
    real,
    reply,
    rows,
)

from aiw_scoring import engine_litellm, engine_rerun_run
from aiw_scoring.engine_request import build_messages, build_request
from aiw_scoring.engine_rerun import RerunRefusal, plan_rerun
from aiw_scoring.engine_rerun_run import run_rerun, summary
from aiw_scoring.engine_runner import Response
from aiw_scoring.engine_saved import score_run
from aiw_scoring.hashes import digest
from aiw_scoring.rubric import load_rubric
from aiw_scoring.step_scorer_control import RunControl
from aiw_scoring.step_scorer_io import answer_path


@pytest.fixture
def saved(tmp_path, monkeypatch):
    return prepare(tmp_path, monkeypatch)


def test_each_sent_body_is_the_draft13_request(saved):
    root, cases = saved
    plan, judge = plan_rerun(root, SOURCE, RUBRIC), Judge(cases)
    assert real(plan, judge)[0] == 0
    spec = load_rubric(RUBRIC)
    assert sorted(sid for sid, _ in judge.bodies) == sorted(SESSIONS)
    for sid, raw in judge.bodies:
        nonce = json.loads(raw)["metadata"]["nonce"]
        facts = plan.facts[plan.config["tasks"][sid]]
        # Built here from the packet text, not from the plan.
        messages = build_messages(spec, "description", facts, packet_text(sid))
        expected = build_request(
            spec, "description", messages, facts=facts, model=MODEL, reasoning_effort="high",
            nonce=nonce,
        )  # fmt: skip
        assert nonce and raw == json.dumps(expected).encode("utf-8")


@pytest.mark.parametrize(
    ("missing", "name"),
    [
        ("packet.md", "packet.md"),
        ("facts-sheet.json", "facts-sheet.json"),
        ("", "facts-sheet.json"),
    ],
)
def test_a_missing_packet_is_a_k1_mismatch(saved, monkeypatch, capsys, missing, name):
    root, _ = saved
    folder, sid = root / "packets" / SESSIONS[1], SESSIONS[1]
    if missing:
        (folder / missing).unlink()
    else:
        # The whole folder: the first file read names the row.
        shutil.rmtree(folder)
    pin = json.loads((root / SOURCE / "config.json").read_text())["sha256"]["packets"][sid]
    no_route(monkeypatch)
    code, lines = cli(args(root, "--run-name", RUN, "--env-file", str(root / "absent")), capsys)
    assert (code, lines[0]["refusal"], lines[0]["k1"]["mismatch_count"]) == (
        4, "engine_rerun_k1_packet_mismatch", 1,
    )  # fmt: skip
    assert lines[0]["mismatches"] == [
        dict(session=sid, file=name, expected=pin[name], request=None)
    ]
    assert not (root / RUN).exists()


def test_resume_recalls_a_missing_answer_and_refuses_new_code(saved, monkeypatch):
    root, cases = saved
    plan = plan_rerun(root, SOURCE, RUBRIC)
    assert real(plan, Judge(cases))[0] == 0
    (root / RUN / "answers" / SESSIONS[1] / "description.r1.json").unlink()
    judge = Judge(cases)
    code, counts = real(plan, judge, resume=True)
    assert (code, counts["skipped"], counts["accepted"], judge.calls) == (0, 2, 1, SESSIONS[1:2])
    assert (root / RUN / "answers" / SESSIONS[1] / "description.r1.json").is_file()
    monkeypatch.setattr(engine_rerun_run, "provenance", lambda: dict(CODE, git_head="f" * 40))
    with pytest.raises(RerunRefusal, match="engine_rerun_resume_config_changed"):
        real(plan, judge, resume=True)
    assert len(judge.calls) == 1


def test_a_failed_resume_deletes_the_earlier_description_files(saved, tmp_path):
    root, cases = saved
    plan, victim, out = plan_rerun(root, SOURCE, RUBRIC), SESSIONS[0], root / RUN
    assert real(plan, Judge(cases))[0] == 0
    # A kill between write_cell and the accepted row leaves both files without the row.
    kept = [r for r in rows(root) if (r["session"], r["result"]) != (victim, "accepted")]
    (out / "calls.jsonl").write_bytes(b"".join(json.dumps(r).encode() + b"\n" for r in kept))
    code, counts = real(plan, Judge(cases, failing={victim}), resume=True)
    assert (code, counts["skipped"], counts["failed"]) == (2, 2, 1)
    assert not answer_path(out, victim, "description", 1).exists()
    assert sorted(path.name for path in (out / "derived" / victim).iterdir()) == [
        f"{dim}.r1.json" for dim in ("delegation", "diligence", "discernment")
    ]
    with pytest.raises(FileNotFoundError):
        score_run(root, RUN, tmp_path / "saved-out", RUBRIC)


def test_config_is_on_disk_before_the_first_call(saved, monkeypatch):
    root, cases = saved
    plan, lock = plan_rerun(root, SOURCE, RUBRIC), engine_rerun_run.run_lock

    def crash(_out):
        raise OSError("synthetic crash")

    monkeypatch.setattr(engine_rerun_run, "run_lock", crash)
    with pytest.raises(OSError):
        real(plan, Judge(cases))
    assert json.loads((root / RUN / "config.json").read_text())["sessions"] == SESSIONS
    monkeypatch.setattr(engine_rerun_run, "run_lock", lock)
    judge = Judge(cases)
    code, counts = real(plan, judge, resume=True)
    assert (code, counts["accepted"], len(judge.calls)) == (0, 3, 3)


def test_sigint_ends_a_retry_wait_at_once_and_exits_130(saved):
    root, cases = saved
    plan, judge, timers = plan_rerun(root, SOURCE, RUBRIC), Judge(cases, {SESSIONS[0]}), []

    def transport_for(sid):
        route = judge.transport_for(sid)

        class Route:
            def send(self, body):
                if not timers:
                    # SIGINT comes 0.2 s into the 20 s retry wait after this 503.
                    timers.append(threading.Timer(0.2, os.kill, (os.getpid(), signal.SIGINT)))
                    timers[0].start()
                return route.send(body)

        return Route()

    begin = time.monotonic()
    try:
        code, counts = run_rerun(
            plan, RUN, transport_for, dry_run=False, base_url_sha256=ROUTE, max_workers=1,
            jitter=lambda _low, _high: 20,
        )  # fmt: skip
    finally:
        timers[0].cancel()
    # The default wait is control.cancelled.wait: the signal ends it.
    assert time.monotonic() - begin < 10
    assert (code, counts["stop_reason"], counts["accepted"]) == (130, "cancelled", 0)
    assert judge.calls == SESSIONS[:1]


def test_http_401_stops_the_run_with_exit_2(saved):
    root, _ = saved
    calls = []

    class Refused:
        def send(self, body):
            calls.append(body)
            return Response(401, b"{}")

    plan = plan_rerun(root, SOURCE, RUBRIC)
    code, counts = run_rerun(
        plan, RUN, lambda _sid: Refused(), dry_run=False, base_url_sha256=ROUTE, max_workers=1
    )
    assert (code, counts["stop_reason"], len(calls)) == (2, "authentication_failed", 1)


def test_exit_code_when_every_pending_session_fails():
    # 200 sessions: one failure is not over 1%, so only the all-pending rule gives 2.
    rerun = SimpleNamespace(control=RunControl(), code_errors=set())
    failed = SimpleNamespace(answer=None, failure="attempt_budget_exhausted")
    accepted = SimpleNamespace(answer={}, failure=None)
    sessions = [str(n) for n in range(200)]
    assert summary(rerun, sessions, ["0"], {"0": failed}, [])[0] == 2
    assert summary(rerun, sessions, ["0", "1"], {"0": failed, "1": accepted}, [])[0] == 1
    assert summary(rerun, sessions, ["0"], {"0": accepted}, [])[0] == 0


def test_cli_real_run_hashes_the_url_and_runs_preflight(saved, monkeypatch, capsys):
    root, cases = saved
    script = importlib.import_module("engine_rerun_description")
    base, key, checked, sent = "https://proxy.invalid/v1", "synthetic-key-7f", [], []
    argv = args(root, "--run-name", RUN, "--env-file", str(root / "synthetic-env"))

    def unreadable(_env_file):
        raise OSError("synthetic")

    monkeypatch.setattr(script, "credentials", unreadable)
    code, lines = cli(argv, capsys)
    assert (code, lines[-1]) == (4, {"refusal": "start_refused: credentials:OSError"})
    monkeypatch.setattr(script, "credentials", lambda _env_file: (base, key))
    monkeypatch.setattr(script, "preflight", lambda *values: checked.append(values) or "tls")

    class Reply(io.BytesIO):
        status, headers = 200, {}

        def __enter__(self):
            return self

    def urlopen(request, timeout, context):
        sid = next(s for s in SESSIONS if s in request.data.decode())
        sent.append((request.full_url, context))
        return Reply(reply(dict(cases[sid]["answers"]["description"], des_off_topic=[])).body)

    monkeypatch.setattr(engine_litellm.urllib.request, "urlopen", urlopen)
    code, lines = cli(argv, capsys)
    assert (code, lines[-1]["accepted"], checked) == (0, 3, [(base, key, MODEL)])
    assert set(sent) == {(base + "/chat/completions", "tls")} and len(sent) == 3
    config = json.loads((root / RUN / "config.json").read_text())
    assert config["base_url_sha256"] == digest(base.encode()) != digest(key.encode())
    written = b"".join(p.read_bytes() for p in (root / RUN).rglob("*") if p.is_file())
    assert base.encode() not in written and key.encode() not in written
    assert base not in json.dumps(lines) and key not in json.dumps(lines)


def test_a_bad_input_pin_exits_4(saved, monkeypatch, capsys):
    root, _ = saved
    sheet = root / "packets" / SESSIONS[0] / "facts-sheet.json"
    sheet.write_bytes(sheet.read_bytes() + b" ")
    no_route(monkeypatch)
    code, lines = cli(args(root, "--run-name", RUN, "--env-file", str(root / "absent")), capsys)
    assert (code, lines[0]) == (4, {"refusal": "replay_hash_mismatch"})


def test_requested_entries_are_checked_and_never_echoed(saved):
    root, _ = saved
    text = "Jordan Ellis note"
    for wanted, code in [
        ([SESSIONS[0], text], "engine_rerun_sessions_invalid"),
        ([SESSIONS[0].upper()], "engine_rerun_sessions_invalid"),
        (["00000000-0000-0000-0000-00000000ffff"], "engine_rerun_session_not_in_source"),
    ]:
        with pytest.raises(RerunRefusal, match=code) as raised:
            plan_rerun(root, SOURCE, RUBRIC, sessions=wanted)
        bad = wanted[-1:]
        assert raised.value.ids == dict(count=1, sha256=digest(json.dumps(bad).encode()))


def test_journal_keeps_only_numbers_and_short_tokens(saved):
    root, cases = saved
    plan, sid = plan_rerun(root, SOURCE, RUBRIC, sessions=SESSIONS[:1]), SESSIONS[0]
    usage = {
        "prompt_tokens": "lots",
        "completion_tokens": 3,
        "completion_tokens_details": {"reasoning_tokens": True},
        "prompt_tokens_details": {"cached_tokens": "few"},
    }
    content = json.dumps(dict(cases[sid]["answers"]["description"], des_off_topic=[]))
    envelope = dict(
        model="Jordan Ellis judge",
        usage=usage,
        choices=[{"message": {"content": content}, "finish_reason": "stop: note from Jordan"}],
    )
    headers = {"x-litellm-call-id": "a" * 81, "x-litellm-model-group": "argon-1"}

    class Route:
        def send(self, body):
            return Response(200, json.dumps(envelope).encode(), headers)

    assert run_rerun(plan, RUN, lambda _sid: Route(), dry_run=False, base_url_sha256=ROUTE)[0] == 0
    [row] = rows(root)

    def sha(value):
        return "sha256:" + digest(json.dumps(value).encode())

    assert row["usage"] == {
        "prompt_tokens": sha("lots"),
        "completion_tokens": 3,
        "reasoning_tokens": sha(True),
        "prompt_tokens_details": {"cached_tokens": sha("few")},
    }
    assert (row["model"], row["finish_reason"]) == (
        sha("Jordan Ellis judge"), sha("stop: note from Jordan"),
    )  # fmt: skip
    assert row["headers"] == {
        "x-litellm-call-id": sha("a" * 81),
        "x-litellm-model-group": "argon-1",
    }
    assert isinstance(row["call_ms"], float) and row["session"] == sid
    assert "Jordan" not in (root / RUN / "calls.jsonl").read_text()
    assert engine_rerun_run.scrub({"a key": 1.5}) == {sha("a key"): 1.5}
    assert engine_rerun_run.scrub([float("inf")]) == ["sha256:" + digest(b"Infinity")]
