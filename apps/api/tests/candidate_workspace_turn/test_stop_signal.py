"""Exercise Stop against durable events and an expiring Redis-compatible store."""

import logging
from dataclasses import replace
from queue import Empty
from uuid import UUID

import fakeredis
import litellm
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import event

from app.core import rate_limit
from app.core.config import get_settings
from app.db.session import engine
from app.providers import litellm_stream, registry, workspace_turn_cancellation
from app.providers.litellm_provider import _default_completion_fn
from app.providers.workspace_turn_cancellation import observe_turn_cancellation
from app.repositories.runtime import session_repository
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_turn import turn_progress_store
from litellm_stream_helpers import FakeStream, chunks_for
from test_litellm_stream import CONTEXT, TOOLS, streamed as streamed
from workspace_turn_helpers import _post_message, _record_assistant_turn, _session

REAL_COMPLETION = litellm.completion


@pytest.fixture(autouse=True)
def isolate_turn_caches(monkeypatch):
    progress_store = turn_progress_store.InMemoryTurnProgressStore()
    rate_limit_store = rate_limit.InMemoryRateLimitStore()
    monkeypatch.setattr(turn_progress_store, "get_turn_progress_store", lambda: progress_store)
    monkeypatch.setattr(rate_limit, "get_rate_limit_store", lambda: rate_limit_store)
    monkeypatch.setattr(registry, "_provider_cache", {})


@pytest.fixture
def valkey(monkeypatch):
    connection = fakeredis.FakeRedis(decode_responses=True)
    stop_keys = []
    monkeypatch.setattr(workspace_turn_cancellation, "_stop_store", lambda _redis_url: connection)
    original_set = connection.set

    def record_set(key, value, *args, **kwargs):
        if key.startswith("turn-stop:"):
            stop_keys.append(key)
        return original_set(key, value, *args, **kwargs)

    monkeypatch.setattr(connection, "set", record_set)
    return connection, stop_keys


@pytest.fixture
def stream_clock(monkeypatch):
    class StreamClock:
        now = 0.0
        active = False
        closed_at = None
        until = 20.25
        action = None
        action_at = 0.125

    clock = StreamClock()
    chunks = chunks_for({"choices": [{"message": {"content": "Done."}}]})

    class Pump:
        finished = False

        def __init__(self, _completion, _kwargs, _state):
            self.items = self
            stream = FakeStream(chunks)
            self.output = iter([*(("chunk", chunk) for chunk in stream), ("end", stream)])
            clock.now = 0.0
            clock.active = True
            clock.closed_at = None

        def get(self, *, timeout):
            if clock.now >= clock.until:
                return next(self.output)
            wake = min(clock.now + timeout, clock.until)
            if clock.action is not None and clock.action_at <= wake:
                clock.now, action, clock.action = clock.action_at, clock.action, None
                action()
            clock.now = wake
            raise Empty

        def cancel(self):
            clock.active = False
            clock.closed_at = clock.now

    monkeypatch.setattr(litellm_stream, "monotonic", lambda: clock.now)
    monkeypatch.setattr(litellm_stream, "_Pump", Pump)
    return clock


@pytest.fixture
def turn(client, candidate_headers, monkeypatch):
    session_id = _session()
    message_id = _post_message(client, candidate_headers, session_id, "Check the note.")
    endpoint = f"/v1/sessions/{session_id}/workspace/assistant/turn"
    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", _default_completion_fn)
    monkeypatch.setattr(litellm, "completion", REAL_COMPLETION)

    def post(suffix=""):
        return client.post(endpoint + suffix, headers=candidate_headers, json={"request_message_id": message_id})

    return UUID(session_id), message_id, post


@pytest.fixture
def stop_statements(stream_clock):
    observed = []

    def collect(_conn, _cursor, statement, parameters, _context, _executemany):
        if (
            stream_clock.active
            and statement.startswith("SELECT CASE WHEN")
            and "assistant_turn_state_malformed" in parameters.values()
        ):
            observed.append(stream_clock.now)

    event.listen(engine, "before_cursor_execute", collect)
    try:
        yield observed
    finally:
        event.remove(engine, "before_cursor_execute", collect)


def test_stream_checks_postgres_once_per_five_seconds(turn, valkey, stop_statements):
    _, _, post = turn
    response = post()
    assert response.status_code == 201, response.text
    assert response.json()["kind"] == "assistant_message"
    assert stop_statements == [0.0, 5.0, 10.0, 15.0, 20.0]


@pytest.mark.parametrize("fault", [None, "read", "write"], ids=["healthy", "read-failure", "write-failure"])
def test_stop_during_stream(turn, valkey, stream_clock, stop_statements, monkeypatch, caplog, fault):
    session_id, message_id, post = turn
    connection, keys = valkey
    original_set, original_get = connection.set, connection.get
    stop_responses = []
    committed_at_signal = []

    def set_signal(key, value, *args, **kwargs):
        if key.startswith("turn-stop:"):
            committed_at_signal.append([
                row["payload"]["request_message_id"] for row in session_repository.list_events(session_id)
                if row["event_type"] == "assistant_turn_cancelled"
            ])
            if fault == "write":
                raise RedisConnectionError("private Valkey write detail")
        return original_set(key, value, *args, **kwargs)

    def get_signal(key):
        if fault == "read" and key.startswith("turn-stop:") and stop_responses:
            raise RedisConnectionError("private Valkey read detail")
        return original_get(key)

    monkeypatch.setattr(connection, "set", set_signal)
    monkeypatch.setattr(connection, "get", get_signal)
    stream_clock.action = lambda: stop_responses.append(post("/cancel"))

    response = post()
    [stop] = stop_responses
    assert stop.status_code == 200, stop.text
    stop_id = stop.json()["turn_id"]
    assert stop.json() == {"status": "cancelled", "turn_id": stop_id}
    assert response.status_code == 201, response.text
    assert response.json() == {"kind": "cancelled", "outcome": "cancelled", "turn_id": stop_id}
    assert 0 <= stream_clock.closed_at - stream_clock.action_at <= (5 if fault == "write" else 0.5)
    events = session_repository.list_events(session_id)
    assert [row["event_type"] for row in events if row["payload"].get("assistant_turn_id") == stop_id] == [
        "assistant_turn_started", "assistant_turn_cancelled",
    ]
    assert [row["role"] for row in workspace_service.list_messages(str(session_id))] == ["candidate"]

    if fault:
        assert any(
            record.levelno == logging.WARNING
            and f"workspace_turn_stop_signal_{fault}_failed error_class=ConnectionError" in record.getMessage()
            for record in caplog.records
        )
        assert "private Valkey" not in caplog.text

    if fault is None:
        [key] = keys
        assert connection.ttl(key) > get_settings().assistant_turn_request_timeout_seconds
        assert stop_statements == [0.0]
    else:
        assert stop_statements == [0.0, 5.0 if fault == "write" else 0.5]
    assert committed_at_signal == [[message_id]]


def test_second_stop_republishes_after_failed_write(turn, valkey, stream_clock, stop_statements, monkeypatch):
    session_id, _, post = turn
    connection, keys = valkey
    responses = []
    keys_after_first_stop = []

    def fail_write(*_args, **_kwargs):
        raise RedisConnectionError("Valkey unavailable")

    def stop_twice():
        with monkeypatch.context() as unavailable:
            unavailable.setattr(connection, "set", fail_write)
            responses.append(post("/cancel"))
        keys_after_first_stop.extend(connection.keys("turn-stop:*"))
        responses.append(post("/cancel"))

    stream_clock.action = stop_twice
    response = post()
    first, second = responses
    assert first.status_code == 200, first.text
    assert not keys_after_first_stop
    assert second.status_code == 200, second.text
    assert second.json() == first.json()
    [key] = keys
    assert connection.get(key) is not None
    assert response.status_code == 201, response.text
    assert response.json()["kind"] == "cancelled"
    assert stream_clock.closed_at - stream_clock.action_at <= 0.5
    assert stop_statements == [0.0]
    assert sum(
        row["event_type"] == "assistant_turn_cancelled" for row in session_repository.list_events(session_id)
    ) == 1


@pytest.mark.parametrize("changed_identity", [{"assistant_turn_id": "turn-b"}, {"tenant_id": "other-tenant"}])
def test_stop_signal_is_scoped_to_one_turn(client, candidate_headers, valkey, stream_clock, streamed, changed_identity):
    session_id = _session()
    message_id = _post_message(client, candidate_headers, session_id, "Check the note.")
    _record_assistant_turn(session_id=session_id, request_message_id=message_id,
                           turn_id="turn-a", terminal_event_type=None)
    stop = client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
                       headers=candidate_headers, json={"request_message_id": message_id})
    assert stop.status_code == 200, stop.text
    connection, keys = valkey
    [key] = keys
    assert connection.get(key) is not None

    context = replace(CONTEXT, session_id=session_id, request_message_id=message_id, assistant_turn_id="turn-a")
    other_context = replace(context, **changed_identity)
    with observe_turn_cancellation(lambda: None):
        output = streamed[0].workspace_turn("Hi", tools=TOOLS, context=other_context)
    assert output.content == "Done."
    assert stream_clock.closed_at == stream_clock.until


@pytest.mark.parametrize("error_code", ["assistant_turn_orphaned", "candidate_workspace_mutation_closed"])
def test_durable_failures_interrupt_stream(turn, valkey, stream_clock, stop_statements, error_code):
    session_id, message_id, post = turn

    def fail_turn():
        [start] = [event for event in session_repository.list_events(session_id)
                   if event["event_type"] == "assistant_turn_started"]
        session_repository.append_events(session_id, [{
            "event_type": "assistant_turn_failed",
            "payload": {
                "assistant_turn_id": start["payload"]["assistant_turn_id"],
                "request_message_id": message_id,
                "error_code": error_code,
            },
        }], producer="assistant")

    stream_clock.action = fail_turn
    response = post()
    assert response.json()["error_code"] == error_code, response.text
    assert 0 <= stream_clock.closed_at - stream_clock.action_at <= 5
    assert stop_statements == [0.0, 5.0]
