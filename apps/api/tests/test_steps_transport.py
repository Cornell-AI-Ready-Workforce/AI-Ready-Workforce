"""The steps judge transport on a fake gateway: threads, deadlines, auth stop, lease loss and call records.

Each call's socket is one end of a socket.socketpair(); a thread serves the other end, so no
test opens a network connection.
"""

import json
import socket
import ssl
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from importlib.resources import files
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from aiw_scoring.engine_api import (
    TransportError,
    check_facts,
    facts_overlay,
    load_package_binding,
    load_package_rubric,
    score_session,
    session_dimension_order,
)
from test_aiw_scoring_package import BINDING, SHEETS, SID, StubTransport, records

from app.providers.llm_call_context import (
    JobOwnershipLost,
    JobRuntimeExceeded,
    LLMCallContext,
    current_job_deadline,
    current_job_ownership_lost,
    current_llm_progress,
)
from app.services import steps_transport
from app.services.steps_scoring import JUDGE_EFFORT
from app.services.steps_transport import (
    AUTH_FAILED,
    STEPS_JUDGE_ROUTE,
    StepsTransport,
)

ROUTE = "nto.gemini-4-hydrogen"
CONTEXT = LLMCallContext(tenant_id="tenant_a", purpose="steps_judge", session_id=SID)
PROMPT, ANSWER, ERROR_ECHO = "PROMPT-MARKER", "ANSWER-MARKER", "ERROR-ECHO-MARKER"


def reply(status, body=b"", length=None):
    length = len(body) if length is None else length
    head = f"HTTP/1.1 {status} X\r\nContent-Type: application/json\r\nContent-Length: {length}\r\n"
    return f"{head}Connection: close\r\n\r\n".encode() + body


def at_once(status, body=b""):
    return lambda _request: [(0, reply(status, body))]


class Gateway:
    """The transport's connect. ``answer(request)`` gives (delay, bytes) pieces, sent in order."""

    def __init__(self, answer):
        self.answer, self.requests, self.threads, self.lock = answer, [], [], threading.Lock()
        self.stop = threading.Event()

    def __call__(self, _end):
        client, server = socket.socketpair()
        thread = threading.Thread(target=self.serve, args=(server,), daemon=True)
        with self.lock:
            self.threads.append(thread)
        thread.start()
        return client

    def serve(self, server):
        reader = server.makefile("rb")
        try:
            line, headers = reader.readline().decode().strip(), {}
            while (row := reader.readline()) not in (b"\r\n", b""):
                name, _, value = row.decode().partition(":")
                headers[name.strip().lower()] = value.strip()
            request = dict(line=line, headers=headers, body=reader.read(int(headers["content-length"])))
            with self.lock:
                self.requests.append(request)
            for delay, piece in self.answer(request):
                if self.stop.wait(delay):
                    return
                server.sendall(piece)
        except OSError, KeyError, ValueError:
            return  # the client closed the call first
        finally:
            reader.close()
            server.close()

    def close(self):
        self.stop.set()
        for thread in self.threads:
            thread.join(5)


@pytest.fixture
def gateways():
    made = []

    def make(answer):
        made.append(Gateway(answer))
        return made[-1]

    yield make
    for gateway in made:
        gateway.close()


def envelope():
    usage = dict(prompt_tokens=120, completion_tokens=30, completion_tokens_details=dict(reasoning_tokens=20))
    reply = dict(model="gemini-4-hydrogen", choices=[dict(message=dict(content=ANSWER))], usage=usage)
    return json.dumps(reply).encode()


def body(nonce=None, route=ROUTE):
    request = dict(model=route, messages=[dict(role="user", content=PROMPT)], reasoning_effort="high")
    request["response_format"] = {"type": "json_schema", "json_schema": {"name": "delegation_steps"}}
    return json.dumps(dict(request, metadata=dict(nonce=nonce or uuid4().hex))).encode()


def transport(connect, *, deadline=None, monotonic=time.monotonic, lost=None):
    return StepsTransport(
        base_url="https://litellm.local/",
        api_key="sk-test",
        deadline=monotonic() + 1800 if deadline is None else deadline,
        ownership_lost=lost or threading.Event(),
        context=CONTEXT,
        connect=connect,
        monotonic=monotonic,
    )


def call_lines(caplog, event):
    rows = [json.loads(row.message) for row in caplog.records if row.name == "aiw.llm"]
    return [row for row in rows if row["event"] == event]


@pytest.fixture
def open_transport(monkeypatch):
    settings = steps_transport.get_settings()
    monkeypatch.setattr(settings, "model_provider", "litellm")
    monkeypatch.setattr(settings, "litellm_base_url", "http://litellm.local")
    monkeypatch.setattr(settings, "litellm_api_key", "sk-test")
    monkeypatch.setattr(
        steps_transport, "get_model_catalog_snapshot", lambda: SimpleNamespace(available_models={ROUTE})
    )

    def open(connect, progress, *, deadline=None):
        monkeypatch.setattr(StepsTransport, "_open", lambda self, end: connect(end))
        with (
            current_job_deadline.set(time.monotonic() + 1800 if deadline is None else deadline),
            current_job_ownership_lost.set(threading.Event()),
            current_llm_progress.set(progress),
        ):
            return steps_transport.open_steps_transport(context=CONTEXT)

    return open


@pytest.mark.parametrize("outcome", [200, 500, "timeout", "deadline"])
def test_attempt_end_reports_progress_once(outcome, gateways, open_transport, monkeypatch):
    progress = []
    sock = Mock(spec=socket.socket)

    def receive(_buffer):
        if outcome == "deadline":
            monkeypatch.setattr(steps, "_monotonic", lambda: steps._deadline)
        raise TimeoutError("timed out")

    sock.recv_into.side_effect = receive
    connect = gateways(at_once(outcome)) if isinstance(outcome, int) else lambda end: sock
    deadline = time.monotonic() + 100 if outcome == "deadline" else None
    steps = open_transport(connect, lambda: progress.append(True), deadline=deadline)
    if outcome == "deadline":
        with pytest.raises(JobRuntimeExceeded):
            steps.send(body())
    else:
        result = steps.send(body())
        if isinstance(outcome, int):
            assert result.status == outcome
        else:
            assert result.timeout
    assert progress == [True]


@pytest.mark.parametrize("refusal", ["auth", "no-time"])
def test_refused_call_reports_no_progress(refusal, gateways, open_transport):
    progress = []
    gateway = gateways(at_once(401))
    deadline = time.monotonic() if refusal == "no-time" else None
    steps = open_transport(gateway, lambda: progress.append(True), deadline=deadline)
    if refusal == "auth":
        assert steps.send(body()).status == 401
        assert progress == [True]
        progress.clear()
        assert steps.send(body()).status == 401
    else:
        with pytest.raises(JobRuntimeExceeded):
            steps.send(body())
    assert progress == []
    assert len(gateway.threads) == (1 if refusal == "auth" else 0)


def test_four_threads_send_at_once_through_one_transport(gateways):
    barrier = threading.Barrier(4, timeout=10)

    def answer(_request):
        barrier.wait()  # every call has reached the gateway before any reply
        return [(0, reply(200, envelope()))]

    gateway = gateways(answer)
    steps = transport(gateway)
    bodies = [body(f"nonce-{n}") for n in range(4)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        replies = list(pool.map(steps.send, bodies))

    assert [(reply.status, reply.body) for reply in replies] == [(200, envelope())] * 4
    assert sorted(request["body"] for request in gateway.requests) == sorted(
        request[:-1] + b', "stream": true, "stream_options": {"include_usage": true}}' for request in bodies
    )
    rows = steps.records()
    assert sorted(row.nonce for row in rows) == [f"nonce-{n}" for n in range(4)]
    assert {row.call_id for row in rows} == {request["headers"]["x-litellm-call-id"] for request in gateway.requests}
    assert len({row.call_id for row in rows}) == 4
    for request in gateway.requests:
        assert (request["line"], request["headers"]["host"]) == ("POST /chat/completions HTTP/1.1", "litellm.local")
        assert request["headers"]["authorization"] == "Bearer sk-test"
        assert request["headers"]["cache-control"] == "no-cache, no-store"
        assert request["headers"]["x-litellm-num-retries"] == "0"
        assert request["headers"]["user-agent"] == f"Python-urllib/{sys.version_info.major}.{sys.version_info.minor}"
        assert request["headers"]["connection"] == "close"
    for row in rows:
        assert (row.route, row.model_served, row.status, row.transport_error) == (ROUTE, "gemini-4-hydrogen", 200, None)
        assert (row.prompt_tokens, row.completion_tokens, row.reasoning_tokens) == (120, 30, 20)
        assert row.started_at <= row.ended_at


def score(steps):
    package = files("aiw_scoring")
    pins = {sheet: package.joinpath(sheet).read_bytes() for sheet in SHEETS}
    binding = load_package_binding(BINDING, outside_pins=pins)
    rubric = load_package_rubric("study1-draft13.json", outside_pins={}, binding=binding)
    facts = json.loads(pins[SHEETS[0]])
    check_facts(rubric, 1, facts, facts_overlay(binding))
    return score_session(
        records(),
        facts=facts,
        rubric=rubric,
        scenario_id="study1",
        transport=steps,
        model=STEPS_JUDGE_ROUTE,
        reasoning_effort=JUDGE_EFFORT,
        dimension_order=session_dimension_order(SID),
        sleep=lambda _delay: None,
        jitter="low",
        budget=None,
        control=None,
        max_workers=4,
    )


def test_engine_scores_a_session_on_four_threads_through_the_transport(gateways):
    stub = StubTransport()
    steps = transport(gateways(lambda request: [(0, reply(200, stub.send(request["body"]).body))]))

    result = score(steps)

    assert all(run.failure is None for run in result.runs.values())
    assert stub.models == [ROUTE] * 4
    engine_nonces = {row["nonce"] for run in result.runs.values() for row in run.stages}
    assert sorted(row.nonce for row in steps.records()) == sorted(engine_nonces)
    assert len(steps.records()) == 4


@pytest.mark.parametrize("status", [401, 403])
def test_auth_reply_goes_to_the_engine_and_later_calls_get_a_bare_reply(status, gateways, caplog):
    caplog.set_level("INFO", logger="aiw.llm")
    gateway = gateways(at_once(status, ERROR_ECHO.encode()))
    steps = transport(gateway)

    first, later = steps.send(body()), steps.send(body("nonce-later"))

    assert (first.status, first.body) == (status, ERROR_ECHO.encode())
    assert (later.status, later.body, later.headers) == (status, b"", {})
    assert len(gateway.threads) == 1
    assert [row.status for row in steps.records()] == [status]
    (refused,) = call_lines(caplog, "steps_judge_call_refused")
    assert (refused["code"], refused["nonce"]) == (AUTH_FAILED, "nonce-later")


@pytest.mark.parametrize(
    ("status", "answer", "error"),
    [
        (401, reply(401), None),
        (401, reply(401, b"{", length=10), "IncompleteRead"),  # the body ends early
        (403, reply(403, b"{", length=10), "IncompleteRead"),
    ],
    ids=["401", "401-truncated", "403-truncated"],
)
def test_engine_session_on_an_auth_reply_ends_in_fatal_runs_after_one_request(status, answer, error, gateways, caplog):
    caplog.set_level("INFO", logger="aiw.llm")
    gateway = gateways(lambda _request: [(0, answer)])
    steps = transport(gateway)
    first, replied = threading.Lock(), threading.Event()

    class FirstCallFirst:
        """Holds the other dimensions' calls until the first call has its reply."""

        def send(self, request_body):
            if first.acquire(blocking=False):
                try:
                    return steps.send(request_body)
                finally:
                    replied.set()
            replied.wait(10)
            return steps.send(request_body)

    result = score(FirstCallFirst())

    assert {dim: (run.failure, run.fatal) for dim, run in result.runs.items()} == {
        dim: ("authentication_failed", True) for dim in result.runs
    }
    assert len(gateway.threads) == 1
    (record,) = steps.records()
    assert (record.status, record.transport_error) == (status, error)
    auth_rows = [row for run in result.runs.values() for row in run.stages if row.get("http_status") == status]
    assert record.nonce in {row["nonce"] for row in auth_rows}
    assert len(auth_rows) == 1 + len(call_lines(caplog, "steps_judge_call_refused"))
    assert all(sum(row.get("http_status") == status for row in run.stages) <= 1 for run in result.runs.values())


def test_a_5xx_reply_with_a_truncated_body_reaches_the_engine_as_an_http_status(gateways):
    gateway = gateways(lambda _request: [(0, reply(500, b"{", length=10))])
    steps = transport(gateway)

    result = score(steps)

    rows = [row for run in result.runs.values() for row in run.stages if row.get("http_status") is not None]
    assert {row["errors"][0]["error"] for row in rows} == {"http_500"}
    assert {(run.failure, run.fatal) for run in result.runs.values()} == {("transport", False)}
    assert {(row.status, row.transport_error) for row in steps.records()} == {(500, "IncompleteRead")}
    assert len(steps.records()) == len(gateway.requests) == len(rows)


@pytest.mark.parametrize(
    ("pieces", "status"),
    [
        ([(30, reply(200, envelope()))], None),  # headers come after the deadline
        ([(0, reply(200, length=40))] + [(0.05, b" ")] * 40, None),  # each piece is in time; the whole body is not
        ([(0, reply(500, length=40))] + [(0.05, b" ")] * 40, 500),  # the same for an error body
    ],
    ids=["delayed-headers", "slow-body", "slow-error-body"],
)
def test_a_call_ends_at_the_job_deadline(pieces, status, gateways, monkeypatch, caplog):
    caplog.set_level("INFO", logger="aiw.llm")
    monkeypatch.setattr(steps_transport, "MIN_CALL_SECONDS", 0.0)
    steps = transport(gateways(lambda _request: pieces), deadline=time.monotonic() + 0.3)

    started = time.monotonic()
    with pytest.raises(JobRuntimeExceeded, match="^job_runtime_exceeded$"):
        steps.send(body())

    assert time.monotonic() - started < 1.5
    (row,) = steps.records()
    assert (row.status, row.transport_error) == (status, "job_runtime_exceeded")
    assert [line["transport_error"] for line in call_lines(caplog, "steps_judge_call")] == ["job_runtime_exceeded"]


def test_a_slow_body_past_the_lab_call_timeout_is_a_timeout_reply(gateways, monkeypatch):
    monkeypatch.setattr(steps_transport, "CALL_TIMEOUT_SECONDS", 0.3)
    pieces = [(0, reply(200, length=40))] + [(0.05, b" ")] * 40
    steps = transport(gateways(lambda _request: pieces))

    assert steps.send(body()) == TransportError("TimeoutError", timeout=True)
    assert [row.transport_error for row in steps.records()] == ["TimeoutError"]


def test_an_operating_system_timeout_before_the_job_deadline_is_a_timeout_reply():
    def connect(_end):
        raise TimeoutError("timed out")

    steps = transport(connect, deadline=time.monotonic() + 100)

    assert steps.send(body()) == TransportError("TimeoutError", timeout=True)
    assert [row.timeout_seconds < 100 for row in steps.records()] == [True]


def test_backoff_sleep_ends_at_the_job_deadline_or_at_lease_loss(monkeypatch):
    clock, waits = [0.0], []
    lost = threading.Event()

    def wait(seconds):
        waits.append(seconds)
        if not lost.is_set():
            clock[0] += seconds
        return lost.is_set()

    monkeypatch.setattr(lost, "wait", wait)
    connect = Mock(side_effect=AssertionError("backoff must not connect"))
    near = transport(connect, deadline=0.25, monotonic=lambda: clock[0], lost=lost)
    far = transport(connect, monotonic=lambda: clock[0], lost=lost)

    near.sleep(0.125)
    assert clock[0] == 0.125 and waits == [0.125]
    near.sleep(60)
    assert clock[0] == 0.25 and waits == [0.125, 0.125]
    near.sleep(60)
    assert clock[0] == 0.25 and waits[-1] == 0.0
    lost.set()
    far.sleep(60)
    assert waits[-1] == 60
    connect.assert_not_called()


def test_call_timeout_is_the_remaining_job_time_at_most_the_lab_timeout(gateways):
    clock = [0.0]
    gateway = gateways(at_once(200, envelope()))
    steps = transport(gateway, deadline=1800.0, monotonic=lambda: clock[0])

    for now in (0.0, 1500.0, 1795.0):
        clock[0] = now
        assert steps.send(body()).status == 200

    timeouts = [request["headers"]["x-litellm-timeout"] for request in gateway.requests]
    assert timeouts == ["600.0", "300.0", "5.0"]
    assert [row.timeout_seconds for row in steps.records()] == [600.0, 300.0, 5.0]


def test_too_little_job_time_refuses_the_call_without_a_request(gateways, caplog):
    caplog.set_level("INFO", logger="aiw.llm")
    gateway = gateways(at_once(200, envelope()))
    steps = transport(gateway, deadline=1800.0, monotonic=lambda: 1795.5)

    with pytest.raises(JobRuntimeExceeded, match="^job_runtime_exceeded$"):
        steps.send(body())

    assert gateway.threads == [] and steps.records() == ()
    (refused,) = call_lines(caplog, "steps_judge_call_refused")
    assert (refused["code"], refused["remaining_seconds"], refused["tenant_id"]) == (
        "job_runtime_exceeded",
        4.5,
        "tenant_a",
    )


def test_lease_loss_refuses_the_next_call_without_a_request(gateways):
    lost = threading.Event()
    gateway = gateways(at_once(200, envelope()))
    steps = transport(gateway, lost=lost)
    assert steps.send(body()).status == 200

    lost.set()
    with pytest.raises(JobOwnershipLost, match="^job_ownership_lost$"):
        steps.send(body())

    assert len(gateway.threads) == 1 and len(steps.records()) == 1


def test_one_call_record_and_one_log_line_per_call_without_text(gateways, caplog):
    caplog.set_level("INFO", logger="aiw.llm")
    echo = ERROR_ECHO.encode()
    answers = iter([reply(200, envelope()), reply(429, echo), reply(500, echo), reply(200, b"{", length=10)])
    gateway = gateways(lambda _request: [(0, next(answers))])

    def refuse(error):
        def connect(_end):
            raise error

        return connect

    connects = iter([gateway] * 4 + [refuse(TimeoutError("timed out")), refuse(ssl.SSLCertVerificationError("bad"))])
    steps = transport(lambda end: next(connects)(end))

    replies = [steps.send(body(f"nonce-{n}")) for n in range(6)]

    assert [reply.status for reply in replies[:3]] == [200, 429, 500]
    assert replies[2].body == echo
    assert replies[3:] == [
        TransportError("IncompleteRead"),
        TransportError("TimeoutError", timeout=True),
        TransportError("SSLCertVerificationError", certificate=True),
    ]
    rows = steps.records()
    assert [row.nonce for row in rows] == [f"nonce-{n}" for n in range(6)]
    assert [row.status for row in rows] == [200, 429, 500, None, None, None]
    errors = [None, None, None, "IncompleteRead", "TimeoutError", "SSLCertVerificationError"]
    assert [row.transport_error for row in rows] == errors
    lines = call_lines(caplog, "steps_judge_call")
    assert [line["call_id"] for line in lines] == [row.call_id for row in rows]
    assert lines[0]["model_served"] == "gemini-4-hydrogen" and lines[0]["route"] == ROUTE
    assert lines[0]["prompt_tokens"] == 120 and lines[0]["started_at"] == rows[0].started_at.isoformat()
    for secret in (PROMPT, ANSWER, ERROR_ECHO, "sk-test"):
        assert secret not in caplog.text
    assert "sk-test" not in repr(steps)
