"""Failures remain visible even when the engine retries or a job raises."""

import json
from unittest.mock import Mock

import pytest
from aiw_scoring.engine_runner import DimensionRequest, run_dimension
from aiw_scoring.step_scorer_control import RunControl

import test_scoring_diagnostic_live as live
from scripts.scoring_diagnostics.observation import Journal, ObservedTransport, record_verdict
from scripts.scoring_diagnostics.report import summarize
from test_scoring_diagnostic_stream import (
    gateway_factory as gateway_factory,
    judge_body,
    make_transport,
    stream_bytes,
    stream_reply,
)
from test_steps_transport import reply


# Header parsing is independent of the kind and transport; retain each value and each branch.
@pytest.mark.parametrize("stream,kind,duration,overhead,expected", [
    *[pytest.param(stream, kind, "123.6", "7.4", (124, 7),
                   id=f"numeric-{kind}-{mode}")
      for stream, mode in ((False, "production"), (True, "stream")) for kind in ("judge", "card")],
    pytest.param(True, "judge", "0", "0.0", (0, 0), id="zero-judge-stream"),
    pytest.param(True, "judge", None, None, (None, None), id="missing-judge-stream"),
    pytest.param(True, "judge", "PRIVATE-MALFORMED", "NaN", (None, None), id="malformed-judge-stream"),
])
def test_gateway_timings_reach_call_journal_and_report(
    tmp_path, gateway_factory, stream, kind, duration, overhead, expected,
):
    content = '{"gateway_duration_ms":9999,"gateway_overhead_ms":8888,"content":"PRIVATE-CONTENT"}'
    request = json.loads(judge_body())
    if kind == "card":
        request["response_format"]["json_schema"]["name"] = "feedback_assistant_cards"
    streamed = stream and kind == "judge"
    response = stream_reply(stream_bytes(content)) if streamed else reply(200, content.encode())
    response = response.replace(b"x-litellm-response-duration-ms: 2\r\n", b"")
    headers = b"X-Private-Header: PRIVATE-HEADER\r\n"
    for name, value in (("X-LiteLLM-Response-Duration-Ms", duration), ("X-LiteLLM-Overhead-Duration-Ms", overhead)):
        if value is not None:
            headers += f"{name}: {value}\r\n".encode()
    response = response.replace(b"Connection: close", headers + b"Connection: close")
    inner = make_transport(gateway_factory(lambda _: [(0, response)]), stream=stream)
    path = tmp_path / "timings.jsonl"
    journal = Journal(path)
    journal.append("setup")
    try:
        ObservedTransport(inner, journal).send(json.dumps(request).encode())
    finally:
        journal.close()
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    (call,) = [row for row in rows if row["event"] == "call"]
    fields = ("gateway_duration_ms", "gateway_overhead_ms")
    assert tuple(call[field] for field in fields) == expected
    report = summarize(path, rubric=None, reference_derive=None)
    assert tuple(report["calls"][0][field] for field in fields) == expected
    assert "PRIVATE" not in path.read_text() + json.dumps(report)


def test_cancellation_before_send_records_a_stop_without_a_call(tmp_path):
    path = tmp_path / "cancelled.jsonl"
    journal = Journal(path)
    journal.append("setup")
    control = RunControl()
    control.stop("authentication_failed")
    wire = Mock(spec=["send"])
    wire.send.side_effect = AssertionError("cancelled invocation must not send")
    try:
        result = run_dimension(
            DimensionRequest("delegation", "nto.gemini-4-argon", "high", {}, {}, "draft_11"),
            [], {}, wire, sleep=lambda _: pytest.fail("cancelled invocation must not wait"),
            control=control, validate=lambda _: pytest.fail("cancelled invocation must not validate"),
            record=lambda row: record_verdict(journal, row),
        )
    finally:
        journal.close()
    assert result.failure == "authentication_failed"
    wire.send.assert_not_called()
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [row["event"] for row in rows] == ["setup", "engine_stop"]
    assert "nonce" not in rows[-1]
    assert rows[-1]["dimension"] == "delegation"
    assert rows[-1]["validation"] == "not_run"
    assert rows[-1]["failed"] is True
    assert rows[-1]["failure_kind"] == "authentication_failed"
    report = summarize(path, rubric=None, reference_derive=None)
    assert report["call_count"] == 0
    assert report["engine_verdicts"] == report["known_call_failures"] == report["unclassified_call_nonces"] == []


def test_rejected_http_200_and_unfinished_attempts_remain_in_the_report(tmp_path):
    path = tmp_path / "run.jsonl"
    journal = Journal(path)
    journal.append("setup")
    journal.append("repeat_start", repeat=1)
    journal.append("call", nonce="rejected", status=200, transport_error=None)
    record_verdict(journal, dict(nonce="rejected", dimension="delegation", validation="failed",
                                errors=[dict(field="private-field", error="private-error-text")]))
    journal.append("call", nonce="accepted", status=200, transport_error=None)
    record_verdict(journal, dict(nonce="accepted", dimension="delegation", validation="passed", errors=[]))
    journal.append("repeat_end", repeat=1, accepted=True)
    journal.append("repeat_start", repeat=2)
    journal.append("call", nonce="interrupted", status=200, transport_error=None)
    journal.append("submit_start")
    journal.close()
    result = summarize(path, rubric=None, reference_derive=None)
    assert result["repeat_attempts"] == 2
    assert result["repeat_completed"] == 1
    assert result["repeat_failed_or_unfinished"] == 1
    assert [row["nonce"] for row in result["known_call_failures"]] == ["rejected"]
    assert result["unclassified_call_nonces"] == ["interrupted"]
    assert result["unfinished_jobs"] == 1
    assert "private-" not in path.read_text()


def test_job_exception_leaves_a_terminal_failure_receipt(tmp_path, monkeypatch):
    path = tmp_path / "failed-job.jsonl"
    journal = Journal(path)
    monkeypatch.setattr(live, "reset_submission", lambda sid: {})
    def refused(*args):
        raise RuntimeError("private failure detail")
    monkeypatch.setattr(live, "submit_frozen", refused)
    with pytest.raises(RuntimeError, match="private failure detail"):
        live.test_full_job(("synthetic", "smoke", journal), monkeypatch)
    journal.close()
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    final = rows[-1]
    assert final["event"] == "full_job_end"
    assert final["error_class"] == "RuntimeError"
    assert final["cards_ok"] is False
    assert final["target_180_met"] is final["target_240_met"] is False
    assert final["elapsed"] >= 0
    assert "private failure detail" not in path.read_text()
