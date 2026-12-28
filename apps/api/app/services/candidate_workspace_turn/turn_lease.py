"""Lease that shows whether the process running an assistant turn is still alive.

The process that runs a turn renews one Valkey key for it. When the key was last renewed more than
``RELEASE_AFTER_SECONDS`` ago, the process is gone and a reader can settle the turn at once. A missing key or an
unreachable store proves nothing, so the reader keeps the 15-minute rule in ``lifecycle``.

A live process can lose Valkey while other processes still reach it. Before a reader could release such a turn,
the owner records ``turn_lease_lost`` in the session's event stream, and that turn keeps the 15-minute rule.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextvars import copy_context
from datetime import timedelta
from functools import lru_cache
from threading import Event, Lock, Thread
from time import monotonic
from types import TracebackType
from typing import Self

from redis import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry

from app.core.config import get_settings

logger = logging.getLogger("aiw.turn_lease")

TURN_LEASE_LOST = "turn_lease_lost"
RENEW_SECONDS = 10.0
# Two missed renewals. The rest of the release window is time to commit ``turn_lease_lost``.
SURRENDER_AFTER_SECONDS = 20.0
RELEASE_AFTER_SECONDS = 45.0
# Longer than the 15-minute rule, so an expired key never matters.
KEY_TTL_MS = 3_600_000


class _InMemoryLeaseStore:
    def __init__(self) -> None:
        self._expiries: dict[str, float] = {}
        self._lock = Lock()

    def set(self, key: str, _value: str, *, px: int) -> None:
        with self._lock:
            now = monotonic()
            self._expiries = {entry: expiry for entry, expiry in self._expiries.items() if expiry > now}
            self._expiries[key] = now + px / 1000

    def pttl(self, key: str) -> int:
        with self._lock:
            remaining = self._expiries.get(key, 0.0) - monotonic()
            return int(remaining * 1000) if remaining > 0 else -2


@lru_cache(maxsize=1)
def _lease_store(redis_url: str | None) -> Redis | _InMemoryLeaseStore:
    if not redis_url:
        return _InMemoryLeaseStore()
    return Redis.from_url(
        redis_url, socket_timeout=0.25, socket_connect_timeout=0.25, retry=Retry(NoBackoff(), 0),
    )


def _key(turn_id: str) -> str:
    return f"turn-lease:{turn_id}"


def lease_remaining(turn_id: str) -> timedelta | None:
    """Time until the turn can be released, not positive when its process is gone, or None without proof."""
    try:
        # The key's own countdown gives its age on one clock, whichever hosts wrote and read it.
        ttl_ms = int(_lease_store(get_settings().redis_url).pttl(_key(turn_id)))  # type: ignore[arg-type]  # redis-py types sync and async replies as one union.
    except Exception as exc:
        logger.warning("turn_lease_read_failed error_class=%s", type(exc).__name__)
        return None
    if ttl_ms < 0:
        return None
    return timedelta(seconds=RELEASE_AFTER_SECONDS - (KEY_TTL_MS - ttl_ms) / 1000)


class TurnLease:
    """Renews the lease from ``hold`` until the block ends."""

    def __init__(self) -> None:
        self._stopped = Event()
        self._thread: Thread | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, _type: type[BaseException] | None, _exc: BaseException | None, _tb: TracebackType | None,
    ) -> None:
        self._stopped.set()

    def hold(self, turn_id: str, *, record_loss: Callable[[], None]) -> None:
        """Take the lease before the turn becomes visible; ``record_loss`` commits ``turn_lease_lost``."""
        if self._thread is not None:
            return
        taken_at = monotonic()
        # Without a first renewal no key exists, and the turn keeps the 15-minute rule until one succeeds.
        self._renew(turn_id)
        # The copied context carries the tenant principal that record_loss needs.
        self._thread = Thread(
            target=copy_context().run, args=(self._run, turn_id, record_loss, taken_at),
            name="turn-lease", daemon=True,
        )
        self._thread.start()

    @staticmethod
    def _renew(turn_id: str) -> bool:
        try:
            _lease_store(get_settings().redis_url).set(_key(turn_id), "1", px=KEY_TTL_MS)
        except Exception as exc:
            logger.warning("turn_lease_renew_failed turn_id=%s error_class=%s", turn_id, type(exc).__name__)
            return False
        return True

    def _run(self, turn_id: str, record_loss: Callable[[], None], renewed_at: float) -> None:
        while not self._stopped.wait(RENEW_SECONDS):
            attempted_at = monotonic()
            if self._renew(turn_id):
                renewed_at = attempted_at
            elif attempted_at - renewed_at >= SURRENDER_AFTER_SECONDS:
                try:
                    record_loss()
                except Exception as exc:
                    logger.error("turn_lease_loss_not_recorded turn_id=%s error_class=%s", turn_id, type(exc).__name__)
                else:
                    return
