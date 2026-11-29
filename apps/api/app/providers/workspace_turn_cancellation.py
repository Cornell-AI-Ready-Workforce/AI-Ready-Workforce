"""Carry the durable turn-state check and share committed Stop signals."""

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from threading import Lock
from time import monotonic

from redis import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry

from app.core.config import get_settings

logger = logging.getLogger(__name__)

current_turn_cancel_check: ContextVar[Callable[[], None] | None] = ContextVar("turn_cancel_check", default=None)


@contextmanager
def observe_turn_cancellation(check: Callable[[], None]) -> Iterator[None]:
    token = current_turn_cancel_check.set(check)
    try:
        yield
    finally:
        current_turn_cancel_check.reset(token)


class _InMemoryStopStore:
    def __init__(self) -> None:
        self._expiries: dict[str, float] = {}
        self._lock = Lock()

    def set(self, key: str, _value: str, *, ex: int) -> None:
        with self._lock:
            now = monotonic()
            self._expiries = {entry: expiry for entry, expiry in self._expiries.items() if expiry > now}
            self._expiries[key] = now + ex

    def get(self, key: str) -> str | None:
        with self._lock:
            if self._expiries.get(key, 0.0) > monotonic():
                return "1"
            self._expiries.pop(key, None)
            return None


@lru_cache(maxsize=1)
def _stop_store(redis_url: str | None) -> Redis | _InMemoryStopStore:
    if not redis_url:
        return _InMemoryStopStore()
    # The stream can consult PostgreSQL as soon as a failed Valkey read returns.
    return Redis.from_url(
        redis_url, decode_responses=True, socket_timeout=0.1, socket_connect_timeout=0.1,
        retry=Retry(NoBackoff(), 0),
    )


def turn_stop_key(tenant_id: str, session_id: str, turn_id: str) -> str:
    return f"turn-stop:{len(tenant_id)}:{tenant_id}:{session_id}:{turn_id}"


def publish_turn_stop(key: str, *, ttl_seconds: int) -> None:
    try:
        _stop_store(get_settings().redis_url).set(key, "1", ex=ttl_seconds)
    except Exception as exc:
        logger.warning("workspace_turn_stop_signal_write_failed error_class=%s", type(exc).__name__)


def read_turn_stop(key: str) -> bool | None:
    """Return None when the caller must check PostgreSQL for this tick."""
    try:
        return _stop_store(get_settings().redis_url).get(key) is not None
    except Exception as exc:
        logger.warning("workspace_turn_stop_signal_read_failed error_class=%s", type(exc).__name__)
        return None
