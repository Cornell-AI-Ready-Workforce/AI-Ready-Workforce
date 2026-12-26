import json
from dataclasses import asdict
from unittest.mock import patch

import pytest
from aiw_scoring.engine_api import Response, TransportError
from aiw_scoring.engine_runner import AttemptBudget, DimensionRequest, run_dimension
from aiw_scoring.step_scorer_http import response_metadata
from test_steps_stream_support import HEAD, TAIL, USAGE, Route, body, event, stream, CONTEXT

from app.services import steps_scoring, steps_stream

ROUTE_HEADERS = {
    'x-litellm-call-id': 'synthetic-route-call', 'x-litellm-attempted-retries': '0',
    'x-litellm-attempted-fallbacks': '0', 'x-litellm-model-group': 'synthetic-group',
}


def run(transport, *, budget=None, sleeps=None):
    request = DimensionRequest('delegation', transport.route, 'high', {}, {}, 'draft_11')
    return run_dimension(request, [{'role': 'user', 'content': 'synthetic-input'}], {'type': 'object'}, transport,
                         validate=lambda content: ({'synthetic': content}, []),
                         budget=budget, sleep=(sleeps.append if sleeps is not None else lambda _: None),
                         jitter=lambda a, b: a)


def with_headers(head=HEAD, headers=ROUTE_HEADERS):
    return head[:-2] + b''.join(f'{k}: {v}\r\n'.encode() for k, v in headers.items()) + b'\r\n'


def test_deployment_id_survives_a_broken_stream_and_reaches_the_lab_row_on_retry(caplog):
    caplog.set_level("INFO", logger="aiw.llm")
    route = Route(
        [(0, with_headers(headers={"X-LiteLLM-Model-ID": "deployment-a"})), (1, stream()[:-14])],
        [(0, with_headers(headers={"X-LiteLLM-Model-ID": "deployment-b"})), (1, stream())],
    )
    result = run(route.transport())
    assert result.stages[-1]["headers"]["x-litellm-model-id"] == "deployment-b"
    lines = [json.loads(row.message) for row in caplog.records if '"event": "steps_judge_call"' in row.message]
    assert [line["litellm_model_id"] for line in lines] == ["deployment-a", "deployment-b"]
    assert lines[-1]["model_served"] == "synthetic-model"


@pytest.mark.parametrize("usage", [
    pytest.param(USAGE, id="numeric"),
    pytest.param({**USAGE, "prompt_tokens": None}, id="null_prompt"),
    pytest.param({**USAGE, "completion_tokens": None}, id="null_completion"),
    pytest.param({**USAGE, "prompt_tokens_details": {"cached_tokens": None}}, id="null_cached"),
    pytest.param({**USAGE, "prompt_tokens": 12.0}, id="float"),
    pytest.param({**USAGE, "prompt_tokens": "12"}, id="string"),
    pytest.param({**USAGE, "prompt_tokens": -1}, id="negative"),
    pytest.param({**USAGE, "reasoning_tokens": 3, "completion_tokens_details": {}}, id="top_reasoning"),
    pytest.param({**USAGE, "completion_tokens_details": ["synthetic"]}, id="nonobject_details"),
])
def test_engine_and_accounting_rows_match_plain_reply(usage):
    envelope = dict(id='synthetic-id', model='synthetic-model', choices=[dict(index=0,
        message=dict(role='assistant', content='synthetic-output'), finish_reason='stop')], usage=usage)
    data = json.dumps(envelope).encode()
    plain_head = b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n'
    streamed = Route(*[[(0, with_headers()), (1, stream(usage=usage))]] * 8).transport()
    plain = Route(*[[(0, with_headers(plain_head)), (1, data)]] * 8).transport()
    a, b = run(streamed), run(plain)
    assert a.answer == b.answer
    assert a.failure == b.failure
    if isinstance(usage['completion_tokens_details'], list):
        assert a.answer is None
        assert a.stages[0]['errors'] == [{'field': '$response', 'error': 'invalid_response'}]
    else:
        assert a.answer == {'synthetic': 'synthetic-output'}
    fields = ('usage', 'model', 'finish_reason', 'headers', 'validation', 'result', 'errors')
    assert [{k: row[k] for k in fields} for row in a.stages] == [
        {k: row[k] for k in fields} for row in b.stages]
    assert json.dumps([row['usage'] for row in a.stages], sort_keys=True) == json.dumps(
        [row['usage'] for row in b.stages], sort_keys=True)
    calls = []
    for transport in (streamed, plain):
        recorded = []
        with patch.object(steps_scoring, 'record_llm_call', side_effect=lambda **kw: recorded.append(kw)):
            steps_scoring._record_calls(CONTEXT, transport, 'high', [])
        calls.append(recorded)
    # Stream observations have no counterpart in a plain JSON reply. Usage and cost still match.
    excluded = {'request_fingerprint', 'gateway_call_id', 'latency_ms', 'first_chunk_ms', 'first_output_ms'}
    assert [{k: v for k, v in call.items() if k not in excluded} for call in calls[0]] == [
        {k: v for k, v in call.items() if k not in excluded} for call in calls[1]]
    assert len(calls[0]) == len(a.stages) == len(b.stages)
    assert calls[0][0]['request_params'].keys() == {
        'route', 'reasoning_effort', 'timeout_seconds', 'http_status', 'reasoning_tokens'}
    assert all(call['raw_response_body'] == '' for group in calls for call in group)
    record_fields = ('model_served', 'prompt_tokens', 'completion_tokens', 'reasoning_tokens')
    assert [{k: asdict(record)[k] for k in record_fields} for record in streamed.records()] == [
        {k: asdict(record)[k] for k in record_fields} for record in plain.records()]
    row = {}
    assert response_metadata(row, envelope, ROUTE_HEADERS) is False
    assert row['usage']['prompt_tokens_details']['cached_tokens'] == usage['prompt_tokens_details']['cached_tokens']


@pytest.mark.parametrize(('data', 'failure', 'backoff'), [
    (b'data: {synthetic-bad}\n\n', 'transport:StreamMalformed', 'transport_retry'),
    (event(error={'code': 429, 'message': 'synthetic-private-error'}), 'provider_rate_limit', 'rate_limit_retry'),
    (event(error={'type': 'resource_exhausted'}), 'provider_rate_limit', 'rate_limit_retry'),
    (stream(usage=None), 'transport:StreamNoUsage', 'transport_retry'),
    (stream(finish='error'), 'transport:StreamFinishError', 'transport_retry'),
    (stream()[:-14], 'transport:StreamBroken', 'transport_retry'),
    (event(error={'code': 'synthetic-code'}), 'transport:StreamErrorEvent', 'transport_retry'),
])
def test_engine_failure_class_and_stream_only_retries(data, failure, backoff, caplog):
    caplog.set_level('INFO', logger='aiw.llm')
    route = Route([(0, HEAD), (1, data)], [(0, HEAD), (1, stream())])
    transport = route.transport()
    sleeps = []
    result = run(transport, sleeps=sleeps)
    assert result.failure is None
    assert result.stages[0]['errors'] == [{'field': '$http', 'error': failure}]
    assert result.stages[1]['attempt_kind'] == backoff
    assert len(transport.records()) == len(route.sockets) == 2
    assert all(sock.request()[1].endswith(TAIL) for sock in route.sockets)
    assert 'synthetic-private-error' not in caplog.text + repr(transport.records())


@pytest.mark.parametrize("failure", ["malformed", "gap_stall"])
def test_failed_stream_with_fallback_header_keeps_its_error(failure, monkeypatch):
    if failure == "gap_stall":
        monkeypatch.setattr(steps_stream, "JUDGE_GAP_LIMIT_SECONDS", steps_stream.CARD_GAP_LIMIT_SECONDS)
    route = Route([(0, with_headers(headers={**ROUTE_HEADERS, 'x-litellm-attempted-fallbacks': '1'})),
                   (steps_stream.CARD_GAP_LIMIT_SECONDS + 1 if failure == "gap_stall" else 1,
                    b'data: {synthetic-bad}\n\n')], [(0, HEAD), (1, stream())])
    transport = route.transport()
    result = run(transport)
    if failure == "gap_stall":
        assert route.starts == [0, steps_stream.CARD_GAP_LIMIT_SECONDS]
        assert result.budget.calls == len(result.stages) == 1
        assert transport.records()[0].transport_error == "stall_gap"
        assert transport.records()[0].nonce == transport.records()[1].nonce
    else:
        assert result.stages[0]['errors'] == [{'field': '$http', 'error': 'transport:StreamMalformed'}]
        assert result.stages[0]['http_status'] is None
        assert transport.records()[0].transport_error == "StreamMalformed"
    assert result.failure is None


@pytest.mark.parametrize(("kind", "status", "error"), [
    ("malformed", 200, "StreamMalformed"),
    ("timeout", 200, "TimeoutError"),
    ("plain_short", 200, "IncompleteRead"),
    ("plain_short", 500, None),
])
def test_failed_read_with_fallback_preserves_transport_error_and_non_2xx_rule(kind, status, error):
    headers = {**ROUTE_HEADERS, "x-litellm-attempted-fallbacks": "1"}
    if kind == "plain_short":
        head = (f"HTTP/1.1 {status} X\r\nContent-Type: application/json\r\n"
                "Content-Length: 8\r\nConnection: close\r\n\r\n").encode()
        pieces = [(0, with_headers(head, headers)), (1, b"{}")]
    else:
        pieces = [(0, with_headers(headers=headers)),
                  (601 if kind == "timeout" else 1, b"data: {synthetic-bad}\n\n")]
    route = Route(pieces)
    transport = route.transport()
    reply = transport.send(body())
    if error is None:
        assert isinstance(reply, Response)
        assert (reply.status, reply.body) == (500, b"")
        assert reply.headers["x-litellm-attempted-fallbacks"] == "1"
    else:
        assert reply == TransportError(error, timeout=kind == "timeout")
        assert transport.records()[0].status is None
    assert transport.records()[0].transport_error == (error or "IncompleteRead")
    assert len(route.sockets) == len(transport.records()) == 1
    assert route.sockets[0].closed


def test_timeout_with_fallback_counts_toward_read_timeout_budget():
    headers = {**ROUTE_HEADERS, "x-litellm-attempted-fallbacks": "1"}
    pieces = [(0, with_headers(headers=headers)), (601, b"data: [DONE]\n\n")]
    route = Route(pieces, pieces)
    transport = route.transport()
    sleeps = []
    result = run(transport, sleeps=sleeps)
    assert result.failure == "read_timeout"
    assert result.budget.timeout_ended and not result.recoverable
    assert result.budget.calls == len(result.stages) == len(route.sockets) == 2
    assert result.budget.transport_retries == 1
    assert sleeps == [0]
    assert route.clock() == 1200
    assert [row["errors"] for row in result.stages] == [
        [{"field": "$http", "error": "transport:TimeoutError"}]] * 2
    assert [record.transport_error for record in transport.records()] == ["TimeoutError"] * 2
    assert [record.total_ms for record in transport.records()] == [600000] * 2


def test_valid_joined_reply_with_fallback_still_reaches_engine_fallback_check():
    headers = {**ROUTE_HEADERS, "x-litellm-attempted-fallbacks": "1"}
    route = Route([(0, with_headers(headers=headers)), (1, stream())], [(0, HEAD), (1, stream())])
    transport = route.transport()
    sleeps = []
    result = run(transport, sleeps=sleeps)
    assert result.failure is None
    assert result.stages[0]["errors"] == [{"field": "$http", "error": "route_fallback"}]
    assert result.stages[0]["headers"]["x-litellm-attempted-fallbacks"] == "1"
    assert result.budget.calls == len(result.stages) == len(route.sockets) == 2
    assert result.budget.transport_retries == 0 and sleeps == [5]
    assert transport.records()[0].status == 200 and transport.records()[0].transport_error is None


def test_stall_does_not_consume_engine_attempt_budget(monkeypatch):
    monkeypatch.setattr(steps_stream, 'JUDGE_HEADER_LIMIT_SECONDS', 240.0)
    route = Route([(241, HEAD)], [(0, HEAD), (1, stream())])
    budget = AttemptBudget()
    result = run(route.transport(), budget=budget)
    assert budget.calls == 1 and len(result.stages) == 1
    assert len(route.sockets) == 2
    assert [json.loads(sock.request()[1])['metadata']['nonce'] for sock in route.sockets] == [
        result.stages[0]['nonce']] * 2
