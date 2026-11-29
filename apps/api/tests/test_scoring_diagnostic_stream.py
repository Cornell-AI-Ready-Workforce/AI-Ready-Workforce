"""The diagnostic speaks SSE over real sockets and returns only completed judge replies."""

import json
import ssl
import threading
import time

import pytest
from aiw_scoring.engine_api import TransportError
from app.services.steps_stream import STREAM_TAIL
from app.services.steps_stream_parser import StreamParser
from scripts.scoring_diagnostics.streaming import StreamingStepsTransport
from test_steps_transport import CONTEXT, Gateway, ROUTE, body, reply, score

from app.providers.llm_call_context import JobOwnershipLost, JobRuntimeExceeded
from app.services import steps_transport
from app.services.steps_smoke_transport import judge_answer
from app.services.steps_transport import StepsTransport


@pytest.fixture
def gateway_factory():
    made = []

    class TrackedGateway(Gateway):
        def __init__(self, answer):
            super().__init__(answer)
            self.clients = []

        def __call__(self, end):
            client = super().__call__(end)
            self.clients.append(client)
            return client

    def make(answer):
        gateway = TrackedGateway(answer)
        made.append(gateway)
        return gateway

    yield make
    for gateway in made:
        assert all(client.fileno() == -1 for client in gateway.clients)
        gateway.close()
        assert all(not thread.is_alive() for thread in gateway.threads)


def make_transport(connect, *, stream=True, lost=None, deadline=None):
    return (StreamingStepsTransport if stream else StepsTransport)(
        base_url="https://litellm.local/", api_key="sk-test", connect=connect,
        deadline=deadline or time.monotonic() + 1800,
        ownership_lost=lost or threading.Event(), context=CONTEXT,
    )


def judge_body():
    payload = json.loads(body("nonce-test"))
    payload["response_format"] = {"type": "json_schema", "json_schema": {
        "name": "delegation_steps", "strict": True, "schema": {"type": "object"},
    }}
    return json.dumps(payload).encode()


def event(value, newline=b"\n"):
    data = json.dumps(value, ensure_ascii=False).encode()
    return b"data: " + data + newline + newline


def chunk(delta=None, *, finish=None, usage=None):
    return {
        "id": "chatcmpl-diagnostic", "model": ROUTE, "object": "chat.completion.chunk",
        "system_fingerprint": "SECRET-FINGERPRINT", "provider_metadata": {"token": "SECRET-METADATA"},
        "choices": [] if delta is None else [{"index": 0, "delta": delta, "finish_reason": finish}],
        "usage": usage,
    }


def stream_bytes(content, *, finish="stop", done=True, usage=True, usage_delta=None):
    data = b": heartbeat\n\n" + event(chunk({"role": "assistant"}))
    data += event(chunk({"reasoning_content": "SECRET-REASONING"}))
    middle = len(content) // 2
    for piece in (content[:middle], content[middle:]):
        data += event(chunk({"content": piece}), newline=b"\r\n")
    if finish is not None:
        data += event(chunk({}, finish=finish))
    if usage:
        data += event(chunk(usage_delta, usage={"prompt_tokens": 120, "completion_tokens": 30,
                                  "completion_tokens_details": {"reasoning_tokens": 20},
                                  "prompt_tokens_details": {"cached_tokens": 11}}))
    return data + (b"data: [DONE]\n\n" if done else b"")


def stream_reply(data, *, content_type="text/event-stream", declared_length=None):
    length = len(data) if declared_length is None else declared_length
    return (f"HTTP/1.1 200 OK\r\nContent-Type: {content_type}\r\nContent-Length: {length}\r\n"
            "x-litellm-response-duration-ms: 2\r\nConnection: close\r\n\r\n").encode() + data


@pytest.mark.parametrize("usage_delta", [None, {}, {"content": None, "reasoning_content": "", "role": "assistant"}])
def test_fragmented_stream_request_parity_and_private_telemetry(gateway_factory, caplog, usage_delta):
    caplog.set_level("INFO", logger="aiw.llm")
    content = '{"answer":"é SECRET-ANSWER"}'
    response = stream_reply(stream_bytes(content, usage_delta=usage_delta))
    gateway = gateway_factory(lambda _: [(0, response[i:i + 3]) for i in range(0, len(response), 3)])
    transport = make_transport(gateway)
    original = judge_body()
    result = transport.send(original)
    assert not isinstance(result, TransportError), result

    assert json.loads(gateway.requests[0]["body"]) == {
        **json.loads(original), "stream": True, "stream_options": {"include_usage": True},
    }
    assert gateway.requests[0]["headers"]["x-litellm-num-retries"] == "0"
    assert json.loads(result.body) == {
        "id": "chatcmpl-diagnostic", "model": ROUTE,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 120, "completion_tokens": 30,
                  "completion_tokens_details": {"reasoning_tokens": 20},
                  "prompt_tokens_details": {"cached_tokens": 11}},
    }
    assert "x-litellm-response-duration-ms" not in result.headers
    (record,) = transport.records()
    assert (record.prompt_tokens, record.completion_tokens, record.reasoning_tokens) == (120, 30, 20)
    (timing,) = transport.stream_records()
    assert 0 <= timing["first_event_ms"] <= timing["first_payload_ms"] <= timing["finish_ms"]
    assert timing["finish_ms"] <= timing["usage_ms"] <= timing["stream_end_ms"]
    assert timing["heartbeat_count"] == 1
    assert timing["payload_event_count"] == 3
    assert timing["finish_reason"] == "stop"
    assert timing["usage_missing"] is False
    assert timing["done_received"] is True
    assert timing["final_chunk_metadata"] == [
        dict(event_ms=when, id_present=True, model=ROUTE, system_fingerprint_present=True,
             provider_specific_keys=["provider_metadata"])
        for when in (timing["finish_ms"], timing["usage_ms"])
    ]
    evidence = caplog.text + json.dumps(transport.stream_records())
    for secret in ("SECRET", "PROMPT-MARKER"):
        assert secret not in evidence


def test_event_gaps_and_payload_times_are_distinct():
    telemetry = {}
    clock = iter((40, 45, 70, 75, 90, 95, 100, 105))
    parser = StreamParser(telemetry, lambda: next(clock))
    parser.feed(b": heartbeat\n\n")
    for delta in ({"reasoning_content": "private"}, {"reasoning_details": ["private"]},
                  {"content": "{"}, {"content": "}"}):
        parser.feed(event(chunk(delta)))
    parser.feed(event(chunk({}, finish="stop")))
    parser.feed(event(chunk({}, usage={"completion_tokens": 2})))
    parser.feed(b"data: [DONE]\n\n")
    expected = dict(first_event_wait_ms=40, max_inter_event_gap_ms=25, max_event_gap_ms=40,
                    first_reasoning_payload_ms=45, last_reasoning_payload_ms=70,
                    first_content_payload_ms=75, last_content_payload_ms=90,
                    finish_ms=95, stream_end_ms=105, done_received=True)
    assert {key: telemetry[key] for key in expected} == expected


@pytest.mark.parametrize(("data", "error"), [
    (event({"error": {"code": "synthetic_error", "message": "SECRET-ERROR"}}), "StreamErrorEvent"),
    (stream_bytes('{}', finish=None), "StreamFinishError"),
    (stream_bytes('{}', done=False), "StreamBroken"),
    (event(chunk({"refusal": "SECRET-REFUSAL"})), "StreamMalformed"),
    (b"data: {broken SECRET-JSON\n\n", "StreamMalformed"),
    (event(chunk({"tool_calls": [{"id": "secret"}]})), "StreamMalformed"),
    pytest.param(stream_bytes('{}', done=False, usage=False) + event(chunk({}, finish="stop")),
                 "StreamMalformed", id="post_finish_second_finish"),
    *[pytest.param(stream_bytes('{}', done=False, usage=False) + event(chunk({key: "SECRET-PAYLOAD"})),
                   "StreamMalformed", id=f"post_finish_{key}")
      for key in ("content", "reasoning_content", "reasoning", "thinking_blocks", "reasoning_details", "tool_calls", "function_call", "refusal", "audio")],
])
def test_partial_or_invalid_stream_never_returns_an_answer(data, error, gateway_factory, caplog):
    gateway = gateway_factory(lambda _: [(0, stream_reply(data))])
    transport = make_transport(gateway)
    result = transport.send(judge_body())
    assert isinstance(result, TransportError)
    assert result.name == error
    assert len(transport.records()) == 1
    assert "SECRET" not in caplog.text + json.dumps(transport.stream_records())


def test_missing_usage_is_refused_and_cards_use_production_stream(gateway_factory):
    gateway = gateway_factory(lambda request: [(0, stream_reply(stream_bytes('{}', usage=False)))])
    transport = make_transport(gateway)
    assert transport.send(judge_body()) == TransportError("StreamNoUsage")
    (record,) = transport.records()
    assert (record.prompt_tokens, record.completion_tokens, record.reasoning_tokens) == (None, None, None)
    assert transport.stream_records()[0]["usage_missing"] is True
    payload = json.loads(judge_body())
    payload["response_format"]["json_schema"]["name"] = "feedback_assistant_cards"
    cards = json.dumps(payload).encode()
    card_gateway = gateway_factory(lambda _: [(0, stream_reply(stream_bytes('{}')))])
    card_transport = make_transport(card_gateway)
    assert json.loads(card_transport.send(cards).body)["choices"][0]["message"]["content"] == '{}'
    assert card_gateway.requests[0]["body"] == cards[:-1] + STREAM_TAIL
    assert card_transport.stream_records() == ()


def test_complete_stream_and_nonstream_have_identical_validated_cells(gateway_factory):
    def answer(request):
        original = judge_answer(request["body"])
        content = json.loads(original.body)["choices"][0]["message"]["content"]
        return [(0, stream_reply(stream_bytes(content)))]

    streaming = make_transport(gateway_factory(answer))
    regular = make_transport(gateway_factory(lambda request: [(0, reply(200, judge_answer(request["body"]).body))]),
                             stream=False)
    streamed_score, regular_score = score(streaming), score(regular)
    assert all(run.failure is None for run in streamed_score.runs.values())
    assert streamed_score.cells == regular_score.cells
    assert streamed_score.levels == regular_score.levels
    assert {row["level"] for row in streamed_score.levels.values()} == {1}
    assert len(streaming.records()) == len(streaming.stream_records()) == 4


@pytest.mark.parametrize("first_failure", [
    "truncated", "invalid_json", "fallback", "fallback_malformed", "fallback_io", "rate_limit", "stream_rate_limit",
])
def test_engine_owns_retry_after_stream_failure(first_failure, gateway_factory):
    lock, seen = threading.Lock(), set()

    def answer(request):
        request_body = json.loads(request["body"])
        name = request_body["response_format"]["json_schema"]["name"]
        with lock:
            fail = name == "delegation_steps" and name not in seen
            seen.add(name)
        content = json.loads(judge_answer(request["body"]).body)["choices"][0]["message"]["content"]
        if fail and first_failure in {"truncated", "fallback_io"}:
            data = stream_bytes(content, finish=None)
        elif fail and first_failure == "fallback_malformed":
            data = b"data: {broken\n\n"
        elif fail and first_failure == "invalid_json":
            data = stream_bytes('{"broken":')
        elif fail and first_failure == "stream_rate_limit":
            data = event({"error": {"code": "resource_exhausted", "message": "SECRET-ERROR"}})
        else:
            data = stream_bytes(content)
        response = stream_reply(data)
        if fail and first_failure == "fallback_io":
            response = (b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n"
                        b"x-litellm-attempted-fallbacks: 1\r\nConnection: close\r\n\r\n")
            # No last HTTP chunk or SSE completion: response reading raises IncompleteRead.
            response += f"{len(data):x}\r\n".encode() + data.replace(b"data: [DONE]\n\n", b" ") + b"\r\n"
        if fail and first_failure in {"fallback", "fallback_malformed"}:
            response = response.replace(b"Connection: close", b"x-litellm-attempted-fallbacks: 1\r\nConnection: close")
        if fail and first_failure == "rate_limit":
            response = reply(429, b'{"error":{"code":"rate_limit_exceeded"}}')
        return [(0, response)]

    gateway = gateway_factory(answer)
    transport = make_transport(gateway)
    result = score(transport)
    assert all(run.failure is None for run in result.runs.values())
    delegation = result.runs["delegation"]
    assert len(delegation.stages) == 2
    assert delegation.stages[0]["result"] in {"retry", "invalid"}
    assert len(transport.records()) == len(gateway.requests) == 5
    if first_failure == "stream_rate_limit":
        assert delegation.stages[0]["errors"] == [{"field": "$http", "error": "provider_rate_limit"}]
    if first_failure.startswith("fallback"):
        expected = {"fallback": "route_fallback", "fallback_malformed": "transport:StreamMalformed",
                    "fallback_io": "transport:IncompleteRead"}[first_failure]
        assert delegation.stages[0]["errors"] == [{"field": "$http", "error": expected}]
    assert {row["level"] for row in result.levels.values()} == {1}


@pytest.mark.parametrize("stage", ["before_headers", "after_headers", "continuous", "after_finish"])
def test_activity_never_extends_absolute_call_deadline(stage, gateway_factory, monkeypatch):
    monkeypatch.setattr(steps_transport, "CALL_TIMEOUT_SECONDS", 0.12)
    head = stream_reply(b"", declared_length=100000)
    if stage == "before_headers":
        pieces = [(1, head)]
    elif stage == "after_headers":
        pieces = [(0, head), (1, b": late\n\n")]
    elif stage == "continuous":
        pieces = [(0, head)] + [(0.02, b": heartbeat\n\n")] * 40
    else:
        pieces = [(0, head), (0, stream_bytes('{}', done=False)), (1, b"data: [DONE]\n\n")]
    gateway = gateway_factory(lambda _: pieces)
    transport = make_transport(gateway)
    started = time.monotonic()
    result = transport.send(judge_body())
    assert isinstance(result, TransportError) and result.timeout
    assert time.monotonic() - started < 0.7
    assert len(transport.records()) == len(transport.stream_records()) == 1
    assert transport.stream_records()[0]["stream_end_ms"] is None
    if stage == "continuous":
        assert transport.stream_records()[0]["heartbeat_count"] >= 2
    if stage == "before_headers":
        assert transport.records()[0].first_byte_ms is None


def test_job_deadline_classification_survives_streaming(gateway_factory, monkeypatch):
    monkeypatch.setattr(steps_transport, "MIN_CALL_SECONDS", 0)
    gateway = gateway_factory(lambda _: [(0, stream_reply(b"", declared_length=10000)), (1, b"late")])
    transport = make_transport(gateway, deadline=time.monotonic() + 0.12)
    with pytest.raises(JobRuntimeExceeded):
        transport.send(judge_body())
    assert transport.records()[0].transport_error == "job_runtime_exceeded"


@pytest.mark.parametrize("headers_received", [False, True])
def test_ownership_cancellation_closes_silent_stream_and_accounts_once(gateway_factory, headers_received):
    lost = threading.Event()
    pieces = [(0, stream_reply(b"", declared_length=10000))] if headers_received else []
    gateway = gateway_factory(lambda _: [*pieces, (1, b"late")])
    transport = make_transport(gateway, lost=lost)
    timer = threading.Timer(0.05, lost.set)
    timer.start()
    try:
        started = time.monotonic()
        with pytest.raises(JobOwnershipLost):
            transport.send(judge_body())
        assert time.monotonic() - started < 0.7
    finally:
        timer.cancel()
        timer.join()
    assert len(transport.records()) == 1
    assert transport.records()[0].transport_error == "job_ownership_lost"


def test_unsupported_streaming_fails_without_nonstream_fallback(gateway_factory):
    gateway = gateway_factory(lambda _: [(0, reply(200, b'{"choices": []}'))])
    transport = make_transport(gateway)
    result = transport.send(judge_body())
    assert result.name == "steps_stream_unsupported"
    assert len(gateway.requests) == 1


def test_ownership_lost_during_connect_sends_no_request(gateway_factory):
    lost = threading.Event()
    gateway = gateway_factory(lambda _: [(0, stream_reply(stream_bytes('{}')))])

    def connect(end):
        client = gateway(end)
        lost.set()
        return client

    transport = make_transport(connect, lost=lost)
    with pytest.raises(JobOwnershipLost):
        transport.send(judge_body())
    assert not gateway.requests
    assert len(transport.records()) == 1


@pytest.mark.parametrize("status", [401, 403])
def test_auth_status_stops_later_stream_calls(status, gateway_factory):
    gateway = gateway_factory(lambda _: [(0, reply(status, b"PRIVATE-ERROR"))])
    transport = make_transport(gateway)
    assert transport.send(judge_body()).status == status
    assert transport.send(judge_body()).status == status
    assert len(gateway.requests) == len(transport.records()) == 1


def test_tls_failure_keeps_fatal_classification():
    def failed_connect(_end):
        raise ssl.SSLCertVerificationError("SECRET-CERTIFICATE")

    transport = make_transport(failed_connect)
    result = transport.send(judge_body())
    assert result.certificate is True
    assert result.name == "SSLCertVerificationError"
    assert len(transport.records()) == 1


def test_cr_only_sse_delimiters_and_split_utf8_are_reconstructed(gateway_factory):
    data = stream_bytes('{"text":"é"}').replace(b"\r\n", b"\n").replace(b"\n", b"\r")
    response = stream_reply(data)
    gateway = gateway_factory(lambda _: [(0, response[i:i + 1]) for i in range(len(response))])
    result = make_transport(gateway).send(judge_body())
    assert json.loads(result.body)["choices"][0]["message"]["content"] == '{"text":"é"}'


@pytest.mark.parametrize("failure", ["incomplete", "malformed", "timeout", "cancelled"])
def test_failed_stream_keeps_observed_safe_metadata(gateway_factory, monkeypatch, failure, caplog):
    monkeypatch.setattr(steps_transport, "CALL_TIMEOUT_SECONDS", 0.15)
    data = stream_bytes('{"secret":"PRIVATE-ANSWER"}', done=False)
    if failure == "malformed":
        data += b"data: {PRIVATE-MALFORMED\n\n"
    pieces = [(0, stream_reply(data, declared_length=len(data) + (100 if failure in {"timeout", "cancelled"} else 0)))]
    if failure in {"timeout", "cancelled"}:
        pieces.append((1, b"late"))
    lost = threading.Event()
    transport = make_transport(gateway_factory(lambda _: pieces), lost=lost)
    timer = threading.Timer(0.05, lost.set) if failure == "cancelled" else None
    try:
        if timer:
            timer.start()
            with pytest.raises(JobOwnershipLost):
                transport.send(judge_body())
        else:
            assert isinstance(transport.send(judge_body()), TransportError)
    finally:
        if timer:
            timer.cancel()
            timer.join()
    (receipt,) = transport.stream_records()
    assert receipt["http_status"] == 200
    assert receipt["model_served"] == ROUTE
    assert receipt["response_id"] == "chatcmpl-diagnostic"
    assert receipt["reported_usage"] == {
        "prompt_tokens": 120, "completion_tokens": 30,
        "completion_tokens_details": {"reasoning_tokens": 20},
        "prompt_tokens_details": {"cached_tokens": 11},
    }
    assert receipt["usage_missing"] is False
    assert receipt["stream_end_ms"] is None
    assert receipt["done_received"] is False
    assert len(transport.records()) == 1
    # Partial receipts stay separate: no fabricated completed model reply reaches base accounting.
    assert transport.records()[0].prompt_tokens is None
    assert "PRIVATE" not in caplog.text + json.dumps(receipt)
