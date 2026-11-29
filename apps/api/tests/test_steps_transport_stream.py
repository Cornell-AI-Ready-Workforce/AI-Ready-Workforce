import json

import pytest
from aiw_scoring.engine_api import Response, TransportError
from test_steps_stream_support import HEAD, TAIL, USAGE, Route, body, event, stream
from test_steps_transport import gateways as gateways, reply, score, transport
from test_aiw_scoring_package import StubTransport


def lines(caplog):
    return [json.loads(row.message) for row in caplog.records
            if row.name == 'aiw.llm' and json.loads(row.message)['event'] == 'steps_judge_call']


def test_engine_sends_hydrogen_judges_at_high_effort(gateways):
    stub = StubTransport()
    gateway = gateways(lambda request: [(0, reply(200, stub.send(request["body"]).body))])

    result = score(transport(gateway))

    assert all(run.failure is None for run in result.runs.values())
    requests = [json.loads(request["body"]) for request in gateway.requests]
    assert [(request["model"], request["reasoning_effort"]) for request in requests] == [
        ("nto.gemini-4-hydrogen", "high"),
    ] * 4


@pytest.mark.parametrize(('schema', 'effort', 'kind'), [
    ('description_steps', 'high', 'judge'), ('delegation_steps', 'high', 'judge'),
    ('discernment_steps', 'high', 'judge'), ('diligence_steps', 'high', 'judge'),
    ('feedback_assistant_cards', 'medium', 'card'),
])
def test_stream_wire_and_envelope(schema, effort, kind, caplog):
    caplog.set_level('INFO', logger='aiw.llm')
    route = Route([(0, HEAD), (1, stream())])
    transport = route.transport()
    original = body(schema, effort)
    result = transport.send(original)
    assert isinstance(result, Response)
    assert route.sockets[0].request()[1] == original[:-1] + TAIL
    assert json.loads(route.sockets[0].request()[1]) == {
        **json.loads(original), 'stream': True, 'stream_options': {'include_usage': True}}
    envelope = json.loads(result.body)
    assert envelope == dict(id='synthetic-id', model='synthetic-model', usage=USAGE,
        choices=[dict(index=0, message=dict(role='assistant', content='synthetic-output'), finish_reason='stop')])
    record, = transport.records()
    assert (record.model_served, record.prompt_tokens, record.completion_tokens, record.reasoning_tokens) == (
        'synthetic-model', 12, 7, 3)
    row, = lines(caplog)
    assert row['kind'] == kind and row['stream'] is True
    assert row['done'] and row['usage_present'] and row['finish_reason'] == 'stop'
    assert row['request_sent_ms'] == row['headers_ms'] == 0
    assert row['first_body_byte_ms'] == row['first_content_ms'] == row['last_byte_ms'] == 1000
    assert row['reasoning_deltas_before_content'] == 1 and row['content_deltas'] == 1
    assert row['stall'] is None and row['resend'] == 0


@pytest.mark.parametrize('extra', [{'stream': False}, {'stream_options': {}}, {}])
def test_refused_body_makes_no_request(extra):
    route = Route()
    request = body('unknown') if not extra else body(**extra)
    result = route.transport().send(request)
    assert isinstance(result, TransportError)
    assert result.name == ('StreamUnknownKind' if not extra else 'StreamBodyConflict')
    assert route.sockets == []


@pytest.mark.parametrize(('data', 'code'), [
    (b'data: {synthetic-invalid}\n\n', 'StreamMalformed'),
    (b'data: {}\ndata: {}\n\n', 'StreamMalformed'),
    (event(choices=[{'index': 0, 'delta': {}}, {'index': 1, 'delta': {}}]), 'StreamMalformed'),
    (stream() + event({}), 'StreamMalformed'),
    (event(error={'code': 'synthetic-code', 'message': 'synthetic-private-error'}), 'StreamErrorEvent'),
    (stream()[:-14], 'StreamBroken'),
    (event({'content': 'synthetic-partial'}) + b'data: [DONE]\n\n', 'StreamFinishError'),
    (stream(finish='error'), 'StreamFinishError'),
    (stream(usage=None), 'StreamNoUsage'),
])
def test_stream_failure_codes(data, code, caplog):
    route = Route([(0, HEAD), (1, data)])
    transport = route.transport()
    assert transport.send(body()) == TransportError(code)
    assert len(route.sockets) == 1 and route.sockets[0].closed
    assert route.sockets[0].request()[1].endswith(TAIL)
    assert transport.records()[0].prompt_tokens is None
    assert 'synthetic-private-error' not in caplog.text + repr(transport.records())


@pytest.mark.parametrize('failure', [ConnectionResetError('synthetic-private-reset'), OSError('synthetic-private-io')])
def test_stream_read_error_is_broken(failure):
    route = Route([(0, HEAD), (0, event({'content': 'synthetic-partial'})), (1, failure)])
    assert route.transport().send(body()) == TransportError('StreamBroken')


def test_done_does_not_wait_for_close():
    route = Route([(0, HEAD), (1, stream()), (999, b'synthetic-late')])
    assert isinstance(route.transport().send(body()), Response)
    assert route.clock() == 1 and route.sockets[0].closed


def test_plain_200_passes_through_and_logs_stream_false(caplog):
    caplog.set_level('INFO', logger='aiw.llm')
    data = b'{"synthetic": true}'
    head = b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 19\r\n\r\n'
    route = Route([(0, head + data)])
    assert route.transport().send(body()).body == data
    assert lines(caplog)[0]['stream'] is False


@pytest.mark.parametrize('schema', [None, [], {}, 7])
def test_nonstring_kind_is_refused(schema):
    route = Route()
    assert route.transport().send(body(schema)) == TransportError('StreamUnknownKind')
    assert route.sockets == []


def test_first_chunk_must_name_its_model():
    route = Route([(0, HEAD), (0, event({}, model=None)), (1, stream())])
    assert route.transport().send(body()) == TransportError('StreamMalformed')


def test_parser_fragmentation_and_multiline_rejection():
    from app.services.steps_stream_parser import StreamParser, StreamProtocolError
    parser = StreamParser({}, lambda: 0)
    wire = stream('synthetic-é').replace(b'\r\n', b'\n').replace(b'\n', b'\r')
    for byte in wire:
        parser.feed(bytes([byte]))
    parser.feed(b'', final=True)
    assert parser.envelope()['choices'][0]['message']['content'] == 'synthetic-é'
    parser = StreamParser({}, lambda: 0)
    with pytest.raises(StreamProtocolError, match='^StreamMalformed$'):
        parser.feed(event({}).rstrip(b'\n') + b'\ndata: {}\n\n')


@pytest.mark.parametrize('status', [401, 403, 429, 500])
def test_non_200_status_and_sticky_auth_are_unchanged(status):
    header = f'HTTP/1.1 {status} X\r\nContent-Length: 0\r\n\r\n'.encode()
    route = Route([(0, header)])
    transport = route.transport()
    assert transport.send(body()).status == status
    if status in (401, 403):
        assert transport.send(body()).status == status
    assert len(route.sockets) == 1



def test_prompt_content_reasoning_and_error_text_never_reach_logs_or_records(caplog):
    caplog.set_level('INFO', logger='aiw.llm')
    sentinels = ['synthetic-private-input', 'synthetic-private-output', 'synthetic-private-reasoning',
                 'synthetic-private-error']
    data = event({'reasoning_content': sentinels[2]}) + event({'content': sentinels[1]})
    data += event(error={'code': 'synthetic-code', 'message': sentinels[3]})
    route = Route([(0, HEAD), (1, data)])
    transport = route.transport()
    payload = json.loads(body())
    payload['messages'][0]['content'] = sentinels[0]
    result = transport.send(json.dumps(payload).encode())
    assert result == TransportError('StreamErrorEvent')
    assert lines(caplog)[0]['transport_error'] == 'StreamErrorEvent'
    assert not any(value in caplog.text + repr(transport.records()) + repr(result) for value in sentinels)
