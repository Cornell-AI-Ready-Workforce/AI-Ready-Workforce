"""Card stall resends keep identical bytes and release the final attempt's phase limits."""

import pytest
from aiw_scoring.engine_api import Response, TransportError
from test_steps_stream_support import CONTEXT, HEAD, Route, body, stream
from test_steps_transport_stream import lines

from app.providers.llm_call_context import JobOwnershipLost


def test_card_first_resend_answers_within_120_second_header_limit(caplog):
    caplog.set_level('INFO', logger='aiw.llm')
    route = Route([(31, HEAD)], [(119.999, HEAD), (0, stream())])
    ends = []
    transport = route.transport()

    def connect(end):
        ends.append(end)
        return route(end)

    transport._connect = connect
    assert isinstance(transport.send(body('feedback_assistant_cards')), Response)
    assert route.starts == [0, 30]
    assert ends == [30, 150]
    records = transport.records()
    assert [r.resend for r in records] == [0, 1]
    assert [r.transport_error for r in records] == ['stall_headers', None]
    assert records[1].headers_ms == pytest.approx(119999)
    assert lines(caplog)[1]['resend'] == 1
    assert lines(caplog)[1]['stall'] is lines(caplog)[1]['stall_limit_ms'] is None
    assert all(sock.closed for sock in route.sockets)


@pytest.mark.parametrize("schema,dimension,stage", [
    ("feedback_assistant_cards", "delegation", "initial"),
    ("feedback_assistant_review", "review", "review"),
])
def test_diagnostic_cards_inherit_production_resends(tmp_path, schema, dimension, stage):
    from scripts.scoring_diagnostics.observation import Journal, ObservedTransport, record_verdict
    from scripts.scoring_diagnostics.report import summarize
    from scripts.scoring_diagnostics.streaming import StreamingStepsTransport

    route = Route([(31, HEAD)], [(121, HEAD)], [(121, HEAD), (121, stream())])
    base = route.transport()
    transport = StreamingStepsTransport(base_url='http://synthetic.invalid', api_key='synthetic-key',
        deadline=5000, ownership_lost=base._ownership_lost, context=CONTEXT,
        connect=route, monotonic=route.clock)
    path = tmp_path / 'resends.jsonl'
    journal = Journal(path)
    journal.append('setup')
    try:
        assert isinstance(ObservedTransport(transport, journal).send(body(schema, 'medium')), Response)
        record_verdict(journal, dict(nonce='synthetic-nonce', dimension=dimension, stage=stage,
                                     validation='passed', errors=[]))
    finally:
        journal.close()
    assert route.starts == [0, 30, 150]
    assert [r.resend for r in transport.records()] == [0, 1, 2]
    assert transport.stream_records() == ()
    assert all(sock.closed for sock in route.sockets)
    report = summarize(path, rubric=None, reference_derive=None)
    assert report['call_count'] == 3
    assert [row['resend'] for row in report['calls']] == [0, 1, 2]
    assert [row['resend'] for row in report['known_call_failures']] == [0, 1]
    assert report['unclassified_call_nonces'] == []
    verdict, = report['engine_verdicts']
    assert (verdict['dimension'], verdict['stage']) == (dimension, stage)
    assert "synthetic-input" not in path.read_text() and "synthetic-output" not in path.read_text()


def test_card_two_header_stalls_then_unlimited_final_headers_and_gap(caplog):
    caplog.set_level('INFO', logger='aiw.llm')
    route = Route([(31, HEAD)], [(121, HEAD)], [(121, HEAD), (121, stream())])
    transport = route.transport()
    assert isinstance(transport.send(body('feedback_assistant_cards')), Response)
    assert route.starts == [0, 30, 150]
    assert [r.resend for r in transport.records()] == [0, 1, 2]
    rows = lines(caplog)
    assert [row['stall_limit_ms'] for row in rows] == [30000, 120000, None]
    assert [row['stall'] for row in rows] == ['headers', 'headers', None]
    assert [row['total_ms'] for row in rows] == [30000, 120000, 242000]
    requests = [sock.request() for sock in route.sockets]
    assert requests[0][1] == requests[1][1] == requests[2][1]
    assert len({head[b'x-litellm-call-id'] for head, _ in requests}) == 3
    assert [row.nonce for row in transport.records()] == ['synthetic-nonce'] * 3
    assert all(sock.closed for sock in route.sockets)


def test_card_first_resend_keeps_60_second_gap_limit(caplog):
    caplog.set_level('INFO', logger='aiw.llm')
    route = Route([(31, HEAD)], [(100, HEAD), (60, stream())], [(0, HEAD), (0, stream())])
    transport = route.transport()
    assert isinstance(transport.send(body('feedback_assistant_cards')), Response)
    assert route.starts == [0, 30, 190]
    assert [r.transport_error for r in transport.records()] == ['stall_headers', 'stall_gap', None]
    row = lines(caplog)[1]
    assert (row['resend'], row['stall'], row['stall_limit_ms'], row['total_ms']) == (1, 'gap', 60000, 160000)


@pytest.mark.parametrize("schema", ["feedback_assistant_cards", "feedback_assistant_review"])
def test_card_three_failures_return_final_error_and_log_without_fourth_attempt(caplog, schema):
    caplog.set_level('INFO', logger='aiw.llm')
    route = Route([(31, HEAD)], [(121, HEAD)], [(121, HEAD), (1, b'data: {synthetic-bad}\n\n')],
                  [(0, HEAD), (0, stream())])
    transport = route.transport()
    assert transport.send(body(schema, 'medium')) == TransportError('StreamMalformed')
    assert route.starts == [0, 30, 150]
    assert len(route.attempts) == 1
    assert [r.transport_error for r in transport.records()] == ['stall_headers', 'stall_headers', 'StreamMalformed']
    row = lines(caplog)[-1]
    assert (row['resend'], row['stall'], row['stall_limit_ms'], row['total_ms']) == (2, None, None, 122000)
    assert row['transport_error'] == 'StreamMalformed'
    assert all(sock.closed for sock in route.sockets)


def test_judge_still_allows_only_one_resend(caplog):
    caplog.set_level('INFO', logger='aiw.llm')
    route = Route([(301, HEAD)], [(0, HEAD), (1, b'data: {synthetic-bad}\n\n')],
                  [(0, HEAD), (0, stream())])
    transport = route.transport()
    assert transport.send(body()) == TransportError('StreamMalformed')
    assert route.starts == [0, 300] and len(route.attempts) == 1
    rows = lines(caplog)
    assert [row['resend'] for row in rows] == [0, 1]
    assert [row['stall_limit_ms'] for row in rows] == [300000, None]
    assert [row['total_ms'] for row in rows] == [300000, 1000]
    assert all(sock.closed for sock in route.sockets)


@pytest.mark.parametrize('before_resend', [1, 2])
def test_lost_lease_refuses_each_card_resend(before_resend, caplog):
    caplog.set_level('INFO', logger='aiw.llm')
    route = Route([(31, HEAD)], [(121, HEAD)], [(0, HEAD), (0, stream())])
    transport = route.transport()

    def progress():
        if len(transport.records()) == before_resend:
            transport._ownership_lost.set()

    transport._progress = progress
    with pytest.raises(JobOwnershipLost, match='job_ownership_lost'):
        transport.send(body('feedback_assistant_cards'))
    assert route.starts == ([0] if before_resend == 1 else [0, 30])
    assert len(transport.records()) == len(route.sockets) == before_resend
    assert [row['resend'] for row in lines(caplog)] == list(range(before_resend))
    assert all(sock.closed for sock in route.sockets)
