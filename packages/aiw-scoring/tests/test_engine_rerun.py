"""The draft 13 Description re-run driver (L521, L523) on a synthetic saved run."""

import importlib
import json
import shutil
from pathlib import Path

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

from aiw_scoring import engine_rerun, engine_rerun_run
from aiw_scoring.engine_rerun import RerunRefusal, plan_rerun
from aiw_scoring.engine_rerun_run import run_rerun
from aiw_scoring.engine_runner import DimensionRequest, Response, run_dimension
from aiw_scoring.hashes import digest
from aiw_scoring.rubric import DIMENSIONS, SCHEMAS

ROW_KEYS = {
    "attempt_kind", "backend", "backoff_ms", "call_ms", "dimension", "errors", "finish_reason",
    "headers", "http_status", "model", "nonce", "reasoning_effort", "repeat", "result",
    "session", "stage", "usage", "validation", "recovery", "retry_reason",
}  # fmt: skip


@pytest.fixture
def saved(tmp_path, monkeypatch):
    return prepare(tmp_path, monkeypatch)


@pytest.mark.parametrize("where", ["file", "slot", "frame", "tail"])
def test_k1_refuses_one_changed_packet_byte(saved, monkeypatch, capsys, where):
    root, _ = saved
    target = SESSIONS[1]
    if where == "file":
        path = root / "packets" / target / "packet.md"
        path.write_bytes(path.read_bytes().replace(b"caf\xc3\xa9", b"cafe"))
    else:
        build_messages = engine_rerun.build_messages

        def changed(spec, dim, facts, text):
            if text != packet_text(target):
                return build_messages(spec, dim, facts, text)
            if where == "slot":
                return build_messages(spec, dim, facts, text.replace("café", "cafe"))
            # The packet bytes are intact, but the prompt frame around them changed: one
            # byte in front, or one byte of the tail at the same length.
            messages = build_messages(spec, dim, facts, text)
            content = messages[0]["content"]
            last = "#" if content[-1] != "#" else "%"
            content = " " + content if where == "frame" else content[:-1] + last
            return [dict(messages[0], content=content)]

        monkeypatch.setattr(engine_rerun, "build_messages", changed)
    with pytest.raises(RerunRefusal) as raised:
        plan_rerun(root, SOURCE, RUBRIC)
    assert str(raised.value) == "engine_rerun_k1_packet_mismatch"
    k1 = raised.value.ids["k1"]
    assert (k1["checked"], k1["equal"], k1["mismatch_count"]) == (3, 2, 1)
    [row] = raised.value.ids["mismatches"]
    assert (row["session"], row["file"]) == (target, "packet.md")
    assert (row["request"] is None) == (where in ("frame", "tail"))
    no_route(monkeypatch)
    code, lines = cli(args(root, "--run-name", RUN, "--env-file", str(root / "absent")), capsys)
    assert code == 4 and lines[0]["refusal"] == "engine_rerun_k1_packet_mismatch"
    assert "zebra" not in json.dumps(lines) and not (root / RUN).exists()


def test_plan_receipts_and_source_rules(saved, tmp_path):
    root, _ = saved
    plan = plan_rerun(root, SOURCE, RUBRIC)
    config = plan.config
    assert plan.k1["mismatch_count"] == 0 and plan.k1["equal"] == 3
    assert (config["model"], config["reasoning_effort"], config["sessions"]) == (
        MODEL, "high", SESSIONS,
    )  # fmt: skip
    assert config["rubric"]["revision"] == "draft_13" and config["rubric"]["sha256"]
    assert set(config["rubric"]["description_prompt_sha256"]) == {"1", "2"}
    assert set(config["sha256"]["description_requests"]) == set(SESSIONS)
    source = (root / SOURCE / "config.json").read_bytes()
    assert config["source"]["config_sha256"] == digest(source)
    assert config["source"]["copied_files"] == 3 * 3 * 2
    contract = json.loads((SCHEMAS / "study1-draft13.json").read_text())
    del contract["description_contract"]
    older = tmp_path / "older.json"
    older.write_text(json.dumps(contract))
    with pytest.raises(RerunRefusal, match="engine_rerun_rubric_without_item_21"):
        plan_rerun(root, SOURCE, older)
    for key, value, code in [
        ("backend", "claude-cli", "engine_rerun_source_backend"),
        ("repeats", 2, "engine_rerun_source_repeats"),
        ("scorer", "draft_13", "engine_rerun_source_version"),
    ]:
        changed = dict(json.loads(source), **{key: value})
        (root / SOURCE / "config.json").write_text(json.dumps(changed))
        with pytest.raises(RerunRefusal, match=code):
            plan_rerun(root, SOURCE, RUBRIC)


def test_output_is_exclusive(saved):
    root, cases = saved
    plan, judge = plan_rerun(root, SOURCE, RUBRIC), Judge(cases)
    assert real(plan, judge)[0] == 0
    before = {p: p.read_bytes() for p in (root / RUN).rglob("*") if p.is_file()}
    with pytest.raises(RerunRefusal, match="engine_rerun_output_exists"):
        real(plan, judge)
    (root / "made-by-hand").mkdir()
    with pytest.raises(RerunRefusal, match="engine_rerun_output_exists"):
        real(plan, judge, name="made-by-hand")
    after = {p: p.read_bytes() for p in (root / RUN).rglob("*") if p.is_file()}
    assert len(judge.calls) == 3 and after == before


def test_resume_skips_complete_sessions_and_recalls_the_rest(saved, capsys):
    root, cases = saved
    plan = plan_rerun(root, SOURCE, RUBRIC)
    first, seen = Judge(cases, failing={SESSIONS[0]}), []

    def sleep(_delay):
        # Q6: each retry row is in calls.jsonl before the wait that follows it.
        seen.append(sum(row["result"] == "retry" for row in rows(root)))

    code, counts = real(plan, first, sleep=sleep)
    assert seen == [1, 2, 3]
    # One failed session of three is over 1%: the legacy exit code 2.
    assert (code, counts["accepted"], counts["failed"]) == (2, 2, 1)
    # Initial call and three transport retries, then one recovery call (legacy limits).
    assert first.calls.count(SESSIONS[0]) == 5 and counts["journal_calls"] == 7
    assert {row["session"] for row in rows(root) if row.get("recovery")} == {SESSIONS[0]}
    # An interrupted write: a missing derived file and a torn last journal line.
    (root / RUN / "derived" / SESSIONS[1] / "description.r1.json").unlink()
    with (root / RUN / "calls.jsonl").open("ab") as stream:
        stream.write(b'{"session": "')
    second = Judge(cases)
    code, counts = real(plan, second, resume=True)
    assert "dropped_incomplete_call_lines=1" in capsys.readouterr().out
    assert (code, counts["skipped"], counts["accepted"]) == (0, 1, 2)
    assert sorted(second.calls) == sorted(SESSIONS[:2])
    # Files without an accepted latest row are not complete.
    journal = rows(root)
    last = max(n for n, row in enumerate(journal) if row["session"] == SESSIONS[2])
    journal[last]["result"] = "failed"
    lines = "".join(json.dumps(row) + "\n" for row in journal)
    (root / RUN / "calls.jsonl").write_text(lines)
    third = Judge(cases)
    code, counts = real(plan, third, resume=True)
    assert (code, counts["skipped"], counts["accepted"], third.calls) == (0, 2, 1, SESSIONS[2:])
    code, counts = real(plan, third, resume=True)
    assert (code, counts["skipped"], counts["accepted"], len(third.calls)) == (0, 3, 0, 1)
    with pytest.raises(RerunRefusal, match="engine_rerun_resume_config_changed"):
        real(plan_rerun(root, SOURCE, RUBRIC, sessions=SESSIONS[:1]), third, resume=True)
    with pytest.raises(RerunRefusal, match="engine_rerun_resume_mode_changed"):
        run_rerun(plan, RUN, third.transport_for, dry_run=True, resume=True)
    with pytest.raises(RerunRefusal, match="engine_rerun_resume_config_missing"):
        real(plan, third, name="never-started", resume=True)


def test_dry_run_makes_no_transport_call(saved, monkeypatch, capsys):
    root, cases = saved
    no_route(monkeypatch)
    code, lines = cli(args(root, "--run-name", "dryrun-r1", "--dry-run"), capsys)
    assert code == 0 and lines[0]["k1"]["mismatch_count"] == 0
    assert (lines[-1]["accepted"], lines[-1]["dry_run"]) == (3, True)
    config = json.loads((root / "dryrun-r1" / "config.json").read_text())
    assert config["dry_run"] is True and "base_url_sha256" not in config
    assert {row["backend"] for row in rows(root, "dryrun-r1")} == {"stub"}
    for sid in SESSIONS:
        raw = (root / "dryrun-r1" / "answers" / sid / "description.r1.json").read_text()
        assert json.loads(raw) == dict(cases[sid]["answers"]["description"], des_off_topic=[])
    plan = plan_rerun(root, SOURCE, RUBRIC)
    with pytest.raises(RerunRefusal, match="engine_rerun_resume_mode_changed"):
        real(plan, Judge(cases), name="dryrun-r1", resume=True)
    for name, dry in [("dry-r2", True), ("dryrun-r2", False)]:
        with pytest.raises(RerunRefusal, match="engine_rerun_dry_run_name"):
            run_rerun(
                plan, name, Judge(cases).transport_for, dry_run=dry,
                base_url_sha256=None if dry else ROUTE,
            )  # fmt: skip
        assert not (root / name).exists()
    code, lines = cli(args(root, "--run-name", "x", "--dry-run", "--env-file", "y"), capsys)
    assert (code, lines[0]) == (4, {"refusal": "engine_rerun_env_file_xor_dry_run"})


def test_merged_run_rescores_without_the_flag_and_a_mixed_run_is_refused(saved, tmp_path, capsys):
    root, cases = saved
    plan = plan_rerun(root, SOURCE, RUBRIC)
    assert real(plan, Judge(cases), max_workers=2)[0] == 0
    config = json.loads((root / RUN / "config.json").read_text())
    assert config["base_url_sha256"] == ROUTE and config["code"] == CODE
    for relative in plan.copies:
        assert (root / RUN / relative).read_bytes() == (root / SOURCE / relative).read_bytes()
    scorer = importlib.import_module("engine_score_saved")

    def score(run, *flag):
        out = tmp_path / "scored" / f"{run}{len(flag)}"
        argv = [*flag, "--runs-root", str(root), "--source-run", run, "--rubric", str(RUBRIC)]
        code = scorer.main([*argv, "--destination", str(out)])
        return code, json.loads(capsys.readouterr().out.splitlines()[-1])

    code, result = score(RUN)
    assert code == 0 and result["dimensions"] == dict.fromkeys(DIMENSIONS, 3)
    flag = "--prompt-predates-item-21"
    assert score(RUN, flag) == (1, {"refusal": "engine_saved_field_present_des_off_topic"})
    shutil.copytree(root / RUN, root / "mixed-r1")
    cell = Path("derived") / SESSIONS[2] / "description.r1.json"
    shutil.copyfile(root / SOURCE / cell, root / "mixed-r1" / cell)
    assert score("mixed-r1") == (1, {"refusal": "engine_saved_missing_field_des_off_topic"})
    assert score("mixed-r1", flag) == (1, {"refusal": "engine_saved_field_present_des_off_topic"})


def test_call_rows_hold_no_prompt_or_answer_text(saved):
    root, cases = saved
    plan = plan_rerun(root, SOURCE, RUBRIC)
    secret = "zebra-quartz answer note"
    judge = Judge(cases)
    first = set()

    def transport_for(sid):
        route = judge.transport_for(sid)

        class Route:
            def send(self, body):
                if sid not in first:
                    # An invalid first answer: the repair turn runs and its row has errors.
                    first.add(sid)
                    return reply({"note": secret})
                return route.send(body)

        return Route()

    code, counts = run_rerun(
        plan, RUN, transport_for, dry_run=False, base_url_sha256=ROUTE, sleep=lambda _s: None
    )
    assert (code, counts["journal_calls"]) == (0, 6)
    journal = rows(root)
    assert {row["result"] for row in journal} == {"invalid", "accepted"}
    assert all(set(row) <= ROW_KEYS for row in journal)
    raw = (root / RUN / "calls.jsonl").read_text()
    message = plan.messages[SESSIONS[0]][0]["content"]
    probes = [secret, "zebra", "café", "Synthetic packet", message[200:260], message[-60:]]
    probes += [json.dumps(cases[SESSIONS[0]]["answers"]["description"])[:60]]
    assert not [probe for probe in probes if probe in raw]


def test_sessions_file_narrows_the_run(saved, monkeypatch, capsys):
    root, cases = saved
    narrow = root.parent / "sessions.txt"
    narrow.write_text(f"# pilot\n{SESSIONS[2]}\n")
    no_route(monkeypatch)
    code, lines = cli(
        args(root, "--run-name", "dryrun-pilot", "--dry-run", "--sessions", str(narrow)), capsys
    )
    assert code == 0 and lines[0]["sessions"] == 1 and lines[-1]["accepted"] == 1
    config = json.loads((root / "dryrun-pilot" / "config.json").read_text())
    assert config["sessions"] == [SESSIONS[2]] and config["session_selection"]["sessions"] == 1
    assert set(config["tasks"]) == {SESSIONS[2]} and config["source"]["sessions"] == 3
    assert {p.name for p in (root / "dryrun-pilot" / "answers").iterdir()} == {SESSIONS[2]}
    assert {row["session"] for row in rows(root, "dryrun-pilot")} == {SESSIONS[2]}
    unknown = "00000000-0000-0000-0000-00000000ffff"
    narrow.write_text(unknown + "\n")
    code, lines = cli(
        args(root, "--run-name", "dryrun-other", "--dry-run", "--sessions", str(narrow)), capsys
    )
    # The entry is reported by count and sha256, never echoed.
    sha = digest(json.dumps([unknown]).encode())
    assert (code, lines[0]) == (
        4, {"refusal": "engine_rerun_session_not_in_source", "count": 1, "sha256": sha},
    )  # fmt: skip


def test_code_failure_stops_the_run_and_resume_recalls(saved, monkeypatch):
    root, cases = saved
    plan, judge = plan_rerun(root, SOURCE, RUBRIC), Judge(cases)

    def broken(*_args):
        raise ValueError("synthetic")

    monkeypatch.setattr(engine_rerun_run, "derive_cell", broken)
    code, counts = real(plan, judge, max_workers=1)
    assert (code, counts["code_errors"], counts["stop_reason"]) == (3, 1, "code_failure")
    failed = [row for row in rows(root) if row["result"] == "code_error"]
    assert len(failed) == 1 and failed[0]["errors"] == [
        {"field": "$code", "error": "code:ValueError"}
    ]
    assert "nonce" in failed[0]
    for folder in ("answers", "derived"):
        assert not list((root / RUN / folder).rglob("description.r1.json"))
    monkeypatch.undo()
    monkeypatch.setattr(engine_rerun_run, "provenance", lambda: dict(CODE))
    assert real(plan, judge, resume=True)[1]["accepted"] == 3


def test_litellm_transport_maps_urllib(monkeypatch):
    import io
    import ssl
    import urllib.error

    from aiw_scoring import engine_litellm
    from aiw_scoring.engine_runner import TransportError

    seen = []

    class Reply(io.BytesIO):
        status, headers = 200, {"x-litellm-attempted-fallbacks": "0"}

        def __enter__(self):
            return self

    outcomes = iter([
        Reply(b"ok"),
        urllib.error.HTTPError("u", 429, "limit", {"Retry-After": "1"}, io.BytesIO(b"slow")),
        urllib.error.URLError(TimeoutError()),
        urllib.error.URLError(ssl.SSLCertVerificationError()),
        ConnectionResetError(),
    ])  # fmt: skip

    def urlopen(request, timeout, context):
        seen.append((request.full_url, dict(request.header_items()), timeout, context))
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(engine_litellm.urllib.request, "urlopen", urlopen)
    route = engine_litellm.LiteLLMTransport("https://proxy.invalid", "synthetic-key", "ctx")
    results = [route.send(b"{}") for _ in range(5)]
    assert results[0] == Response(200, b"ok", Reply.headers)
    assert (results[1].status, results[1].body) == (429, b"slow")
    assert results[2:] == [
        TransportError("TimeoutError", timeout=True),
        TransportError("SSLCertVerificationError", certificate=True),
        TransportError("ConnectionResetError"),
    ]
    url, headers, timeout, context = seen[0]
    assert (url, timeout, context) == ("https://proxy.invalid/chat/completions", 600, "ctx")
    assert headers["Authorization"] == "Bearer synthetic-key"
    assert headers["Cache-control"] == "no-cache, no-store"
    assert "synthetic-key" not in repr(route)


def test_input_and_copy_refusals(saved):
    root, cases = saved
    source = root / SOURCE
    config = json.loads((source / "config.json").read_text())
    sid = SESSIONS[0]
    changed = json.loads(json.dumps(config))
    changed["ai_failure_context"][sid]["packet_ids"] = ["M0"]
    (source / "config.json").write_text(json.dumps(changed))
    with pytest.raises(RerunRefusal, match="engine_rerun_context_mismatch"):
        plan_rerun(root, SOURCE, RUBRIC)
    # A packet facts sheet of the other task, pinned: the packet does not match its task.
    other = (root / "packets" / SESSIONS[2] / "facts-sheet.json").read_bytes()
    sheet = root / "packets" / sid / "facts-sheet.json"
    own = sheet.read_bytes()
    sheet.write_bytes(other)
    changed = json.loads(json.dumps(config))
    changed["sha256"]["packets"][sid]["facts-sheet.json"] = digest(other)
    (source / "config.json").write_text(json.dumps(changed))
    with pytest.raises(RerunRefusal, match="engine_rerun_packet_facts_mismatch"):
        plan_rerun(root, SOURCE, RUBRIC)
    sheet.write_bytes(own)
    (source / "config.json").write_text(json.dumps(config))
    kept = source / "answers" / sid / "diligence.r1.json"
    raw = kept.read_bytes()
    kept.unlink()
    with pytest.raises(RerunRefusal, match="engine_rerun_source_cell_missing"):
        plan_rerun(root, SOURCE, RUBRIC)
    kept.write_bytes(raw)
    plan = plan_rerun(root, SOURCE, RUBRIC)
    with pytest.raises(RerunRefusal, match="engine_rerun_max_workers_invalid"):
        real(plan, Judge(cases), max_workers=0)
    assert real(plan, Judge(cases))[0] == 0
    copy = root / RUN / "derived" / sid / "delegation.r1.json"
    good = copy.read_bytes()
    copy.write_bytes(good + b" ")
    with pytest.raises(RerunRefusal, match="engine_rerun_copy_changed"):
        real(plan, Judge(cases), resume=True)
    copy.write_bytes(good)
    kept.write_bytes(raw + b" ")
    with pytest.raises(RerunRefusal, match="engine_rerun_source_changed"):
        real(plan, Judge(cases), resume=True)


def test_record_receives_each_row_in_order(saved):
    root, cases = saved
    plan, sid = plan_rerun(root, SOURCE, RUBRIC), SESSIONS[0]
    context = plan.config["ai_failure_context"][sid]
    request = DimensionRequest("description", MODEL, "high", plan.facts[1], context, "draft_11")
    good = Judge(cases).transport_for(sid)
    replies = iter([Response(503, b"{}"), reply({"note": "x"}), None])

    class Route:
        def send(self, body):
            scripted = next(replies)
            return good.send(body) if scripted is None else scripted

    seen = []
    result = run_dimension(
        request, plan.messages[sid], plan.schemas[1], Route(), sleep=lambda _s: None,
        record=seen.append,
    )  # fmt: skip
    assert [row["result"] for row in seen] == ["retry", "invalid", "accepted"]
    assert seen == list(result.stages) and result.answer is not None
