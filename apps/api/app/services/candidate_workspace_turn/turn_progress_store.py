"""Live progress of an in-flight assistant turn step (L530): the step, its start, and its latest thought heading.

Production keeps it on the shared Valkey/Redis (``AIW_REDIS_URL``, required at boot in production),
so any API task can read a turn the worker runs. Dev and test use an in-process store.
Progress is best-effort: a failed write is logged and the turn continues. Writes never touch the database.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any, Protocol

from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import RedisError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.core.config import get_settings
from app.providers.llm_call_context import LLMCallContext
from app.services.candidate_workspace_turn.thought_heading import latest_heading

TTL_SECONDS = 600
SOCKET_TIMEOUT_SECONDS = 0.25
# After a lost connection, skip the store for this time: every step, heading and poll would wait for the timeout.
UNREACHABLE_PAUSE_SECONDS = 10.0

logger = logging.getLogger("aiw.turn_progress")


class TurnProgressStore(Protocol):
    def set(self, key: str, value: str, *, ttl_seconds: int) -> None: ...

    def get(self, key: str) -> str | None: ...


class RedisTurnProgressStore:
    def __init__(self, client) -> None:
        self._client = client
        self._paused_until = 0.0

    def set(self, key: str, value: str, *, ttl_seconds: int) -> None:
        self._call(lambda: self._client.set(key, value, ex=ttl_seconds))

    def get(self, key: str) -> str | None:
        return self._call(lambda: self._client.get(key))

    def _call(self, command: Callable[[], Any]) -> Any:
        if time.monotonic() < self._paused_until:
            return None
        try:
            return command()
        except (RedisConnectionError, RedisTimeoutError):
            self._paused_until = time.monotonic() + UNREACHABLE_PAUSE_SECONDS
            raise


class InMemoryTurnProgressStore:
    def __init__(self) -> None:
        self._values: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def set(self, key: str, value: str, *, ttl_seconds: int) -> None:
        with self._lock:
            self._values[key] = (value, time.monotonic() + ttl_seconds)

    def get(self, key: str) -> str | None:
        with self._lock:
            value, expires_at = self._values.get(key, (None, 0.0))
            return value if time.monotonic() < expires_at else None


@lru_cache(maxsize=1)
def get_turn_progress_store() -> TurnProgressStore:
    settings = get_settings()
    if settings.redis_url:
        import redis

        return RedisTurnProgressStore(redis.Redis.from_url(
            settings.redis_url, decode_responses=True,
            socket_timeout=SOCKET_TIMEOUT_SECONDS, socket_connect_timeout=SOCKET_TIMEOUT_SECONDS,
        ))
    return InMemoryTurnProgressStore()


def progress_key(tenant_id: str, session_id: str | None, assistant_turn_id: str | None) -> str:
    return f"turn-progress:{tenant_id}:{session_id}:{assistant_turn_id}"


def read(tenant_id: str, session_id: str, assistant_turn_id: str) -> dict[str, Any] | None:
    """The in-flight step of one turn, or None when no step wrote within the TTL."""
    value = get_turn_progress_store().get(progress_key(tenant_id, session_id, assistant_turn_id))
    return json.loads(value) if value is not None else None


class TurnProgressSink:
    """Progress sink for one workspace-turn provider call; writes at call start and on each heading change."""

    def __init__(self, context: LLMCallContext) -> None:
        self._context = context
        self._key = progress_key(context.tenant_id, context.session_id, context.assistant_turn_id)
        self._started_at = datetime.now(UTC).isoformat()
        self._reasoning = ""
        self._heading: str | None = None
        self._write()

    def on_reasoning_delta(self, text: str) -> None:
        self._reasoning += text
        heading = latest_heading(self._reasoning)
        if heading != self._heading:
            self._heading = heading
            self._write()

    def heading(self) -> str | None:
        return self._heading

    def _write(self) -> None:
        value = {"step_index": self._context.step_index, "started_at": self._started_at, "heading": self._heading}
        try:
            get_turn_progress_store().set(self._key, json.dumps(value), ttl_seconds=TTL_SECONDS)
        except RedisError as exc:
            # Ids and the error type only: the heading is model text about candidate work. The ids go in the
            # message as JSON, like the provider call logs, because the production log format drops ``extra``.
            logger.error(json.dumps({
                "event": "turn_progress_write_failed", "tenant_id": self._context.tenant_id,
                "session_id": self._context.session_id, "assistant_turn_id": self._context.assistant_turn_id,
                "step_index": self._context.step_index, "error_type": type(exc).__name__,
            }))
