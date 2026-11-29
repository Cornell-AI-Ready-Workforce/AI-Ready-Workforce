import sys

import pytest
from aiw_scoring.engine_api import Response, TransportError
from test_steps_stream_support import HEAD, TAIL, Route, body, event, stream
from test_steps_transport_stream import lines

from app.providers.llm_call_context import JobRuntimeExceeded
from app.services import steps_stream


@pytest.mark.parametrize(
    "judge_header,kind,at_boundary",
    [
        pytest.param(None, "judge", False, id="False-judge-None"),
        pytest.param(300.0, "judge", False, id="False-judge-300.0"),
        pytest.param(300.0, "judge", True, id="True-judge-300.0"),
        pytest.param(300.0, "card", False, id="False-card-300.0"),
        pytest.param(300.0, "card", True, id="True-card-300.0"),
    ],
)
def test_header_boundary_and_kind(judge_header, kind, at_boundary, monkeypatch):
    monkeypatch.setattr(steps_stream, 'JUDGE_HEADER_LIMIT_SECONDS', judge_header)
    limit = judge_header if kind == 'judge' else steps_stream.CARD_HEADER_LIMIT_SECONDS
    wait = 500 if limit is None else limit - (0 if at_boundary else 0.001)
    route = Route([(wait, HEAD), (0, stream())], [(100, HEAD), (0, stream())])
    transport = route.transport()
    result = transport.send(body('delegation_steps' if kind == 'judge' else 'feedback_assistant_cards'))
    assert isinstance(result, Response)
    trips = at_boundary and limit is not None
    assert len(route.sockets) == (2 if trips else 1)
    if trips:
        assert route.starts == [0, limit]
        assert [row.transport_error for row in transport.records()] == ['stall_headers', None]
        assert transport.records()[1].total_ms == 100000
    assert all(sock.closed for sock in route.sockets)


@pytest.mark.parametrize(
    "judge_header,kind,at_boundary",
    [
        pytest.param(300.0, "judge", True, id="True-judge-300.0"),
        pytest.param(300.0, "card", False, id="False-card-300.0"),
        pytest.param(300.0, "card", True, id="True-card-300.0"),
    ],
)
def test_gap_boundary_and_kind(kind, at_boundary, judge_header, monkeypatch):
    monkeypatch.setattr(steps_stream, 'JUDGE_HEADER_LIMIT_SECONDS', judge_header)
    limit = steps_stream.CARD_GAP_LIMIT_SECONDS
    wait = limit - (0 if at_boundary else 0.001)
    route = Route([(0, HEAD), (wait, stream())], [(0, HEAD), (500, stream())], [(0, HEAD), (0, stream())])
    transport = route.transport()
    assert isinstance(transport.send(body('delegation_steps' if kind == 'judge' else 'feedback_assistant_cards')), Response)
    trips = at_boundary and kind == 'card'
    assert len(route.sockets) == (3 if trips else 1)
    if trips:
        assert route.starts == [0, limit, 2 * limit]
        assert [r.transport_error for r in transport.records()] == ['stall_gap', 'stall_gap', None]


@pytest.mark.parametrize('piece', [b': synthetic-comment\n\n', b'data: '])
def test_comments_and_partial_lines_do_not_reset_gap(piece):
    limit = steps_stream.CARD_GAP_LIMIT_SECONDS
    route = Route([(0, HEAD), (0, event({}))] + [(10, piece)] * 7,
                  [(0, HEAD), (500, stream())], [(0, HEAD), (0, stream())])
    transport = route.transport()
    assert isinstance(transport.send(body('feedback_assistant_cards')), Response)
    assert route.starts == [0, limit, 2 * limit]
    assert [r.transport_error for r in transport.records()] == ['stall_gap', 'stall_gap', None]


def test_data_lines_reset_gap_and_progress_is_rate_limited(caplog):
    caplog.set_level('INFO', logger='aiw.llm')
    limit = steps_stream.CARD_GAP_LIMIT_SECONDS
    route = Route([(0, HEAD)] + [(limit - 1, event({'reasoning_content': 'synthetic-reasoning'}))] * 4
                  + [(0, stream())])
    progress = []
    transport = route.transport(progress=lambda: progress.append(route.clock()))
    assert isinstance(transport.send(body('feedback_assistant_cards')), Response)
    assert progress == [limit - 1, 2 * (limit - 1), 3 * (limit - 1), 4 * (limit - 1), 4 * (limit - 1)]
    assert lines(caplog)[0]['max_data_gap_ms'] == (limit - 1) * 1000


def test_retry_headers_body_nonce_records_and_no_fourth_attempt(caplog):
    caplog.set_level('INFO', logger='aiw.llm')
    limit = steps_stream.CARD_HEADER_LIMIT_SECONDS
    route = Route([(limit + 1, HEAD)], [(601, HEAD)], [(601, HEAD)])
    transport = route.transport(deadline=limit + 550)
    with pytest.raises(JobRuntimeExceeded):
        transport.send(body('feedback_assistant_cards', 'medium'))
    assert len(route.sockets) == 3
    first, second, third = [sock.request() for sock in route.sockets]
    assert first[1] == second[1] == third[1] == body('feedback_assistant_cards', 'medium')[:-1] + TAIL
    for headers, _ in (first, second, third):
        assert headers[b'authorization'] == b'Bearer synthetic-key'
        assert headers[b'cache-control'] == b'no-cache, no-store'
        assert headers[b'content-type'] == b'application/json'
        assert headers[b'user-agent'] == f'Python-urllib/{sys.version_info.major}.{sys.version_info.minor}'.encode()
        assert headers[b'connection'] == b'close' and headers[b'x-litellm-num-retries'] == b'0'
    assert first[0][b'x-litellm-timeout'] != second[0][b'x-litellm-timeout']
    assert float(first[0][b'x-litellm-timeout']) == limit + 550
    assert second[0][b'x-litellm-timeout'] == b'550.0'
    assert third[0][b'x-litellm-timeout'] == b'430.0'
    assert len({head[b'x-litellm-call-id'] for head, _ in (first, second, third)}) == 3
    records = transport.records()
    assert [r.nonce for r in records] == ['synthetic-nonce'] * 3
    assert [r.transport_error for r in records] == ['stall_headers', 'stall_headers', 'job_runtime_exceeded']
    assert all(r.prompt_tokens is None for r in records)
    assert [row['resend'] for row in lines(caplog)] == [0, 1, 2]


@pytest.mark.parametrize('offset', [-1, 0, 1])
def test_job_deadline_dominates_equal_or_later_limit(offset):
    limit = steps_stream.CARD_HEADER_LIMIT_SECONDS
    route = Route([(999, HEAD)], [(999, HEAD)])
    transport = route.transport(deadline=limit + offset)
    with pytest.raises(JobRuntimeExceeded):
        transport.send(body('feedback_assistant_cards'))
    assert len(route.sockets) == 1
    assert transport.records()[0].transport_error == (
        "job_runtime_exceeded" if offset <= 0 else "stall_headers")
    assert route.clock() == (limit + offset if offset <= 0 else limit)


def test_late_stall_and_final_timeout_keep_worker_progress():
    limit = steps_stream.CARD_GAP_LIMIT_SECONDS
    route = Route([(0, HEAD), (limit - 1, event({})), (limit + 1, b': synthetic-late\n\n')],
                  [(601, HEAD)], [(601, HEAD)])
    progress = []
    transport = route.transport(progress=lambda: progress.append(route.clock()))
    assert transport.send(body('feedback_assistant_cards')) == TransportError('TimeoutError', timeout=True)
    assert progress == [limit - 1, 2 * limit - 1, 2 * limit - 1 + 120, 2 * limit - 1 + 120 + 600]
    assert max(b - a for a, b in zip([0] + progress, progress)) <= 600


@pytest.mark.parametrize(('end', 'code', 'connected', 'headers'), [
    ('answer', None, True, True),
    ('headers', 'stall_headers', True, False),
    ('gap', 'stall_gap', True, True),
    ('timeout', 'TimeoutError', True, False),
    ('deadline', 'job_runtime_exceeded', True, False),
    ('malformed', 'StreamMalformed', True, True),
    ('connect', 'TimeoutError', False, False),
])
def test_log_end_codes_and_null_phases(end, code, connected, headers, caplog, monkeypatch):
    caplog.set_level('INFO', logger='aiw.llm')
    if end == 'timeout':
        monkeypatch.setattr(steps_stream, 'JUDGE_HEADER_LIMIT_SECONDS', None)
    schema = 'feedback_assistant_cards' if end in {'headers', 'gap'} else 'delegation_steps'
    if end in {'timeout', 'deadline', 'headers', 'connect'}:
        pieces = [(601, HEAD)]
    elif end == 'gap':
        pieces = [(0, HEAD), (steps_stream.CARD_GAP_LIMIT_SECONDS + 1, stream())]
    else:
        pieces = [(0, HEAD), (1, stream() if end == 'answer' else b'data: {synthetic-bad}\n\n')]
    route = Route(pieces, [(0, HEAD), (0, stream())])
    transport = route.transport(deadline=100 if end == 'deadline' else 5000)
    if end == 'connect':
        def connect(_end):
            raise TimeoutError('synthetic-private-socket-error')
        transport._connect = connect
    if end == 'deadline':
        with pytest.raises(JobRuntimeExceeded):
            transport.send(body(schema))
    else:
        transport.send(body(schema))
    row = lines(caplog)[0]
    required = {'kind', 'resend', 'stream', 'request_sent_ms', 'first_body_byte_ms', 'first_content_ms',
        'last_byte_ms', 'max_data_gap_ms', 'max_gap_before_content_ms', 'max_gap_after_content_ms',
        'comments_before_content', 'reasoning_deltas_before_content', 'content_deltas', 'done',
        'finish_reason', 'usage_present', 'stall', 'stall_limit_ms'}
    assert required <= row.keys()
    assert row['transport_error'] == transport.records()[0].transport_error == code
    assert (row['connect_ms'] is not None) == (row['request_sent_ms'] is not None) == connected
    assert (row['headers_ms'] is not None) == headers
    if not headers:
        assert row['first_body_byte_ms'] is row['first_content_ms'] is None
    assert row['stall'] == (end if end in {'headers', 'gap'} else None)
    if row['stall']:
        limit = (steps_stream.CARD_HEADER_LIMIT_SECONDS if end == 'headers' else steps_stream.CARD_GAP_LIMIT_SECONDS)
        assert row['stall_limit_ms'] == limit * 1000
    else:
        assert row['stall_limit_ms'] is None
    assert 'synthetic-private-socket-error' not in caplog.text + repr(transport.records())


def test_default_judge_uses_locked_header_and_no_gap_limit():
    route = Route([(301, HEAD)], [(500, HEAD), (99, stream())])
    transport = route.transport()
    assert isinstance(transport.send(body()), Response)
    assert route.starts == [0, 300]
    assert [record.transport_error for record in transport.records()] == ['stall_headers', None]


def test_trailing_silence_is_in_gap_metrics(caplog):
    caplog.set_level('INFO', logger='aiw.llm')
    limit = steps_stream.CARD_GAP_LIMIT_SECONDS
    route = Route([(0, HEAD), (1, event({'content': 'synthetic-partial'})), (limit + 1, b'')],
                  [(0, HEAD), (0, stream())])
    assert isinstance(route.transport().send(body('feedback_assistant_cards')), Response)
    row = lines(caplog)[0]
    assert row['max_data_gap_ms'] == limit * 1000
    assert row['max_gap_after_content_ms'] == limit * 1000


def test_early_os_timeout_is_not_a_stall(caplog):
    caplog.set_level('INFO', logger='aiw.llm')
    route = Route([(0.01, TimeoutError('synthetic-early-os-timeout'))])
    transport = route.transport()
    assert transport.send(body()) == TransportError('TimeoutError', timeout=True)
    assert route.starts == [0] and route.clock() == 0.01
    row = lines(caplog)[0]
    assert row['stall'] is None and row['headers_ms'] is None


@pytest.mark.parametrize('rewrite', [False, True])
def test_four_slow_card_paths_stop_at_shared_job_deadline(rewrite):
    from aiw_scoring.cards_b import _CardCell, _Request
    from aiw_scoring.engine_runner import AttemptBudget, RunControl
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from app.providers.llm_call_context import LLMCallContext
    from app.services.steps_transport import StepsTransport
    from test_steps_stream_support import Clock, FakeSocket
    from collections import Counter, deque
    import threading

    barrier = Barrier(4, timeout=5)
    local = threading.local()
    progress = []
    sockets = []

    def now():
        return local.clock()

    def connect(end):
        barrier.wait()
        pieces = [(9999, HEAD)]
        if rewrite and local.connects == 2:
            pieces = [(500, HEAD), (1, stream())]
        local.connects += 1
        sock = FakeSocket(local.clock, deque(pieces))
        sockets.append(sock)
        return sock

    # Leave time after the final HTTP timeout for the engine retry to reach the job deadline.
    deadline = 1000 if rewrite else 800
    control = RunControl()
    transport = StepsTransport(base_url='http://synthetic.invalid', api_key='synthetic-key',
        deadline=deadline, ownership_lost=threading.Event(),
        context=LLMCallContext(tenant_id='tenant_a', purpose='steps_cards'), connect=connect,
        monotonic=now, progress=lambda: progress.append(now()))

    def card(index):
        local.clock, local.connects = Clock(), 0
        cell = _CardCell(_Request(str(index), transport.route, 'medium'), {}, transport,
            AttemptBudget(), control, lambda _: None, lambda a, b: a,
            lambda _: (None, [{'field': '$synthetic', 'error': 'synthetic-invalid'}]), None)
        messages = [{'role': 'user', 'content': 'synthetic-input'}]
        with pytest.raises(JobRuntimeExceeded):
            row, _, accepted = cell.call('initial', messages)
            assert rewrite and row['validation'] == 'failed' and accepted is None
            cell.call('rewrite', messages)
        assert cell.budget.calls == 2
        return now()

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(card, range(4))) == [deadline] * 4
    records = transport.records()
    assert len(records) == len(sockets) == (24 if rewrite else 20)
    assert Counter(record.transport_error for record in records) == (
        {'stall_headers': 16, None: 4, 'job_runtime_exceeded': 4} if rewrite else
        {'stall_headers': 12, 'TimeoutError': 4, 'job_runtime_exceeded': 4})
    assert all(sock.closed for sock in sockets)
    expected = [30, 150, 650, 651, 681, 801, 1000] if rewrite else [30, 150, 750, 780, 800]
    assert sorted(progress) == sorted(expected * 4)


@pytest.mark.parametrize('phase', ['connect', 'send'])
def test_header_limit_includes_connect_and_request_write(phase):
    from test_steps_stream_support import FakeSocket
    from collections import deque

    limit = steps_stream.CARD_HEADER_LIMIT_SECONDS
    route = Route([(100, HEAD), (0, stream())])
    starts, ends = [], []
    first = FakeSocket(route.clock, deque())

    def timeout(*_args):
        route.clock.now = limit
        raise TimeoutError('synthetic-connect-or-send-timeout')

    def connect(end):
        starts.append(route.clock())
        ends.append(end)
        if len(starts) == 1:
            if phase == 'connect':
                timeout()
            first.sendall = timeout
            return first
        return route(end)

    transport = route.transport()
    transport._connect = connect
    assert isinstance(transport.send(body('feedback_assistant_cards')), Response)
    assert starts == [0, limit]
    assert ends == [limit, limit + 120]
    assert [r.transport_error for r in transport.records()] == ['stall_headers', None]
    assert transport.records()[0].headers_ms is None
    if phase == 'send':
        assert first.closed
