import json
import logging
import threading

import pytest
from aiw_scoring.engine_api import Response, TransportError
from test_steps_stream_support import CONTEXT, HEAD, USAGE, Route, body, event, stream
from test_steps_transport_engine_stream import run, with_headers
from test_steps_transport_stream import lines

from app.providers.llm_call_context import JobOwnershipLost
from scripts.scoring_diagnostics.streaming import StreamingStepsTransport


def test_mid_stream_lease_loss_finishes_attempt_then_refuses_next_send():
    route = Route([(0, HEAD), (1, event({})), (1, stream())])
    transport = route.transport()
    connect = transport._connect

    def lose_lease(end):
        sock = connect(end)
        receive = sock.recv_into

        def recv_into(buffer):
            size = receive(buffer)
            if route.clock() >= 1:
                transport._ownership_lost.set()
            return size

        sock.recv_into = recv_into
        return sock

    transport._connect = lose_lease
    result = transport.send(body())
    assert isinstance(result, Response)
    assert json.loads(result.body)["choices"][0]["message"]["content"] == "synthetic-output"
    assert transport.records()[0].transport_error is None
    with pytest.raises(JobOwnershipLost, match="^job_ownership_lost$"):
        transport.send(body())
    assert len(route.sockets) == len(transport.records()) == 1
    assert route.sockets[0].closed


@pytest.mark.parametrize("finish", [{"synthetic": 1}, ["synthetic"]])
def test_nonstring_finish_is_recorded_as_malformed(finish, caplog):
    caplog.set_level("INFO", logger="aiw.llm")
    route = Route([(0, HEAD), (1, stream(finish=finish))])
    transport = route.transport()
    assert transport.send(body()) == TransportError("StreamMalformed")
    assert len(transport.records()) == len(lines(caplog)) == 1
    assert transport.records()[0].transport_error == "StreamMalformed"


@pytest.mark.parametrize("finish", ["eos", None, "error"])
def test_unknown_finish_matches_plain_engine_row_and_only_missing_or_error_fail(finish):
    streamed = Route([(0, HEAD), (1, stream(finish=finish))]).transport()
    if finish != "eos":
        assert streamed.send(body()) == TransportError("StreamFinishError")
        return
    reply = streamed.send(body())
    assert isinstance(reply, Response)
    assert json.loads(reply.body)["choices"][0]["finish_reason"] == "eos"
    streamed = Route([(0, HEAD), (1, stream(finish=finish))]).transport()
    envelope = dict(model="synthetic-model", usage=USAGE, choices=[dict(
        message=dict(role="assistant", content="synthetic-output"), finish_reason=finish)])
    head = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n"
    plain = Route([(0, head), (1, json.dumps(envelope).encode())]).transport()
    a, b = run(streamed), run(plain)
    assert a.failure is b.failure is None
    assert a.answer == b.answer == {"synthetic": "synthetic-output"}
    assert a.stages[0]["finish_reason"] == b.stages[0]["finish_reason"] == "eos"


def test_slow_connect_does_not_restart_header_limit():
    route = Route([(15, HEAD), (0, stream())], [(0, HEAD), (0, stream())])
    transport = route.transport()
    connect = transport._connect
    ends = []

    def slow_connect(end):
        ends.append(end)
        if len(ends) == 1:
            route.clock.now += 20
        return connect(end)

    transport._connect = slow_connect
    assert isinstance(transport.send(body("feedback_assistant_cards")), Response)
    assert ends == [30, 150]
    assert route.starts == [20, 30]
    first, second = transport.records()
    assert (first.connect_ms, first.headers_ms, first.total_ms) == (20000, None, 30000)
    assert first.transport_error == "stall_headers" and second.transport_error is None


def diagnostic(route, connect=None):
    return StreamingStepsTransport(base_url="https://synthetic.invalid", api_key="synthetic-key",
        deadline=5000, ownership_lost=threading.Event(), context=CONTEXT,
        connect=connect or route, monotonic=route.clock)


@pytest.mark.parametrize("is_stream", [True, False])
def test_diagnostic_judge_logs_stream_and_send_time_and_uses_https_host(is_stream, caplog):
    caplog.set_level("INFO", logger="aiw.llm")
    head = HEAD if is_stream else HEAD.replace(b"text/event-stream", b"application/json")
    route = Route([(0, head), (1, stream() if is_stream else b"{}")])
    write_ends = []

    def connect(end):
        route.clock.now += 2
        sock = route(end)
        sendall = sock.sendall

        def write(data):
            route.clock.now += 3
            sendall(data)
            write_ends.append(route.clock())

        sock.sendall = write
        return sock

    transport = diagnostic(route, connect)
    reply = transport.send(body())
    if is_stream:
        assert isinstance(reply, Response)
    else:
        assert reply == TransportError("steps_stream_unsupported")
    row, = lines(caplog)
    assert row["stream"] is is_stream
    assert row["connect_ms"] == 2000
    assert row["request_sent_ms"] == write_ends[-1] * 1000 > row["connect_ms"]
    assert route.sockets[0].request()[0][b"host"] == b"synthetic.invalid"


@pytest.mark.parametrize("finish", ["stop", "length", "content_filter", "eos"])
def test_diagnostic_finish_passes_to_engine_unchanged(finish):
    route = Route([(0, HEAD), (1, stream(finish=finish))])
    reply = diagnostic(route).send(body())
    assert isinstance(reply, Response)
    assert json.loads(reply.body)["choices"][0]["finish_reason"] == finish


@pytest.mark.parametrize(("kind", "error"), [
    ("malformed", "StreamMalformed"), ("eof", "StreamBroken"), ("timeout", "TimeoutError"),
])
def test_diagnostic_failed_stream_with_fallback_keeps_production_error(kind, error):
    head = with_headers(headers={"x-litellm-attempted-fallbacks": "1"})
    data = b"data: {synthetic-bad}\n\n" if kind == "malformed" else stream()[:-14]
    pieces = [(0, head), (601 if kind == "timeout" else 1, data)]
    for route, factory in ((Route(pieces), diagnostic), (Route(pieces), lambda route: route.transport())):
        transport = factory(route)
        assert transport.send(body()) == TransportError(error, timeout=kind == "timeout")
        assert transport.records()[0].status is None
        assert transport.records()[0].transport_error == error
        assert len(route.sockets) == len(transport.records()) == 1
        assert route.sockets[0].closed


@pytest.mark.parametrize("diagnostic_mode", [False, True], ids=["production", "diagnostic"])
def test_rate_limit_event_with_200_response_logs_warning(diagnostic_mode, caplog):
    caplog.set_level("INFO", logger="aiw.llm")
    route = Route([(0, HEAD), (1, event(error={"code": 429}))])
    transport = diagnostic(route) if diagnostic_mode else route.transport()
    assert transport.send(body()).status == 200
    log, = [row for row in caplog.records if row.name == "aiw.llm"]
    assert log.levelno == logging.WARNING
    assert json.loads(log.message)["transport_error"] == "StreamErrorEvent"
    assert transport.records()[0].transport_error == "StreamErrorEvent"


def test_diagnostic_usage_is_filtered_only_in_journal():
    usage = {"prompt_tokens": None, "completion_tokens": "7", "reasoning_tokens": 3,
             "completion_tokens_details": ["synthetic"], "prompt_tokens_details": {"cached_tokens": None}}
    route = Route([(0, HEAD), (1, stream(usage=usage))])
    transport = diagnostic(route)
    reply = transport.send(body())
    assert isinstance(reply, Response)
    assert json.loads(reply.body)["usage"] == usage
    assert transport.stream_records()[0]["reported_usage"] == {
        "completion_tokens": 7, "prompt_tokens_details": {}}


@pytest.mark.parametrize("mode", ["production", "nonstream"])
def test_diagnostic_mode_accepts_production_and_refuses_old_name(mode, tmp_path, monkeypatch):
    import test_scoring_diagnostic_live as live

    source = tmp_path / "synthetic-case.json"
    source.write_bytes(b"synthetic-case")
    output = tmp_path / "synthetic-journal.jsonl"
    for name, value in {"MODE": mode, "OUT": str(output), "CASE": str(source),
                        "CASE_SHA256": live.digest(source.read_bytes()), "LAUNCH": "synthetic-sha",
                        "GATEWAY_ENV": "synthetic-env"}.items():
        monkeypatch.setenv("AIW_DIAGNOSTIC_" + name, value)
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.setattr(live.subprocess, "check_output", lambda command, **kw:
                        "synthetic-sha\n" if "rev-parse" in command else "")
    monkeypatch.setattr(live, "dotenv_values", lambda _: {
        "AIW_LITELLM_BASE_URL": "https://synthetic.invalid", "AIW_LITELLM_API_KEY": "synthetic-key"})
    monkeypatch.setattr(live, "import_case", lambda _: ("synthetic-session", {"representative": True}))
    experiment = live.experiment.__wrapped__(monkeypatch)
    try:
        if mode == "nonstream":
            with pytest.raises(AssertionError):
                next(experiment)
        else:
            sid, selected, _ = next(experiment)
            assert (sid, selected) == ("synthetic-session", "production")
            assert json.loads(output.read_text())["mode"] == "production"
    finally:
        experiment.close()
