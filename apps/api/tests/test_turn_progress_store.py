"""L530 live turn-progress store: key, TTL, write on heading change only, failure logging."""

import json
import logging
from datetime import datetime
from types import SimpleNamespace

import fakeredis
import pytest
from redis.exceptions import RedisError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.core.config import get_settings
from app.providers.llm_call_context import LLMCallContext
from app.services.candidate_workspace_turn import turn_progress_store as progress

CONTEXT = LLMCallContext(tenant_id="tenant_a", purpose="assistant_workspace_turn", session_id="session-1",
                         assistant_turn_id="turn-1", step_index=2)
KEY = "turn-progress:tenant_a:session-1:turn-1"


@pytest.fixture
def redis_client(monkeypatch):
    client = fakeredis.FakeRedis(decode_responses=True)
    store = progress.RedisTurnProgressStore(client)
    monkeypatch.setattr(progress, "get_turn_progress_store", lambda: store)
    return client


def test_sink_writes_the_step_at_call_start(redis_client):
    progress.TurnProgressSink(CONTEXT)

    value = json.loads(redis_client.get(KEY))
    assert (value["step_index"], value["heading"]) == (2, None)
    assert datetime.fromisoformat(value["started_at"]).utcoffset().total_seconds() == 0
    assert 595 <= redis_client.ttl(KEY) <= 600
    assert progress.read("tenant_a", "session-1", "turn-1") == value


def test_sink_writes_again_only_when_the_heading_changes(redis_client, monkeypatch):
    store = progress.get_turn_progress_store()
    writes = []
    set_value = store.set

    def counted(key, value, *, ttl_seconds):
        writes.append(json.loads(value)["heading"])
        set_value(key, value, ttl_seconds=ttl_seconds)

    monkeypatch.setattr(store, "set", counted)
    sink = progress.TurnProgressSink(CONTEXT)
    redis_client.expire(KEY, 5)
    for delta in ("**Planning the Day**\n\nI'm ", "checking the budget.\n\n", "**Planning the Day**\n\nStill.\n\n"):
        sink.on_reasoning_delta(delta)
    assert 595 <= redis_client.ttl(KEY) <= 600
    sink.on_reasoning_delta("**Balancing Budget Needs**\n\n")

    assert writes == [None, "Planning the Day", "Balancing Budget Needs"]
    assert sink.heading() == "Balancing Budget Needs"
    assert progress.read("tenant_a", "session-1", "turn-1")["heading"] == "Balancing Budget Needs"


def test_write_failure_logs_without_heading_text_and_the_turn_continues(monkeypatch, caplog):
    server = fakeredis.FakeServer()
    server.connected = False
    store = progress.RedisTurnProgressStore(fakeredis.FakeRedis(server=server, decode_responses=True))
    monkeypatch.setattr(progress, "get_turn_progress_store", lambda: store)
    caplog.set_level(logging.ERROR, logger="aiw.turn_progress")

    sink = progress.TurnProgressSink(CONTEXT)
    sink.on_reasoning_delta("**Private Heading Words**\n\nbody\n\n")

    assert sink.heading() == "Private Heading Words"
    # The ids live in the message itself: the production log format drops ``extra`` fields.
    records = [record for record in caplog.records if record.name == "aiw.turn_progress"]
    # The heading write came inside the pause after the first failure, so it neither waited nor logged.
    assert [record.levelno for record in records] == [logging.ERROR]
    assert json.loads(records[0].getMessage()) == {
        "event": "turn_progress_write_failed", "tenant_id": "tenant_a", "session_id": "session-1",
        "assistant_turn_id": "turn-1", "step_index": 2, "error_type": "ConnectionError"}
    assert all("Private Heading" not in str(vars(record)) for record in caplog.records)


def test_unreachable_store_is_tried_again_after_the_pause(monkeypatch):
    server = fakeredis.FakeServer()
    store = progress.RedisTurnProgressStore(fakeredis.FakeRedis(server=server, decode_responses=True))
    now = 100.0
    monkeypatch.setattr(progress, "time", SimpleNamespace(monotonic=lambda: now))
    store.set(KEY, "{}", ttl_seconds=600)
    server.connected = False
    with pytest.raises(RedisError):
        store.get(KEY)
    server.connected = True
    assert store.get(KEY) is None
    now += progress.UNREACHABLE_PAUSE_SECONDS
    assert store.get(KEY) == "{}"


def test_store_that_never_answers_is_skipped_during_the_pause():
    commands = []

    class SilentRedis:
        def get(self, key):
            commands.append(key)
            raise RedisTimeoutError("no answer")

    store = progress.RedisTurnProgressStore(SilentRedis())
    with pytest.raises(RedisTimeoutError):
        store.get(KEY)
    assert store.get(KEY) is None
    assert commands == [KEY]


def test_in_process_store_expires_entries():
    store = progress.InMemoryTurnProgressStore()
    store.set(KEY, "{}", ttl_seconds=600)
    assert store.get(KEY) == "{}"
    store.set(KEY, "{}", ttl_seconds=0)
    assert store.get(KEY) is None


def test_store_uses_redis_with_short_socket_timeouts_only_when_configured(monkeypatch):
    settings = get_settings()
    progress.get_turn_progress_store.cache_clear()
    try:
        monkeypatch.setattr(settings, "redis_url", None)
        assert isinstance(progress.get_turn_progress_store(), progress.InMemoryTurnProgressStore)
        progress.get_turn_progress_store.cache_clear()
        monkeypatch.setattr(settings, "redis_url", "redis://localhost:6399/0")
        store = progress.get_turn_progress_store()
        connection = store._client.connection_pool.connection_kwargs
        assert (connection["socket_timeout"], connection["socket_connect_timeout"]) == (0.25, 0.25)
    finally:
        progress.get_turn_progress_store.cache_clear()
