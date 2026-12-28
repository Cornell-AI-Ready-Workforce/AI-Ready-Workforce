"""Per-IP rate limiting for the unauthenticated/abuse-prone routes (audit #9).

The auth, SSO, and dev/bootstrap routes had no throttling: an unauthenticated
caller could flood ``GET /v1/auth/sso/{tenant}/start`` (which persists an
``sso_state`` row per call) or brute-force the bootstrap/login endpoints.

Production runs the limiter on Redis/ElastiCache so the window is shared across
the API tasks (``AIW_REDIS_URL`` is required at boot in production — see
``runtime_guard``). Dev/test fall back to an in-process store so neither local
development nor the test suite needs a Redis server.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from functools import lru_cache
from typing import Protocol

from fastapi import HTTPException, Request, status
from redis.exceptions import RedisError

from app.core.config import get_settings
from app.core.redis_client import short_timeout_redis

# Per-IP fixed-window limits for the abuse-prone unauthenticated / bootstrap
# routes (audit #9). A real browser login or a single test makes only a handful
# of calls against each, so these throttle floods without touching legitimate
# traffic. Shared 60s window.
RATE_LIMIT_WINDOW_SECONDS = 60
SSO_START_RATE_LIMIT = 20
AUTH_TOKEN_RATE_LIMIT = 20
DEV_PORTAL_RATE_LIMIT = 30
EMAIL_SEND_RATE_LIMIT = 20
ORG_INVITE_ACCEPT_RATE_LIMIT = 20


class RateLimitStore(Protocol):
    def count(self, key: str) -> int: ...

    def hit(self, key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]:
        """Record one hit on ``key``; return (allowed, count_in_window)."""
        ...


def limiter_unavailable() -> HTTPException:
    return HTTPException(503, {"error_code": "rate_limiter_unavailable"})


class RedisRateLimitStore:
    """Fixed-window counter on Redis (shared across API tasks).

    ``EXPIRE … NX`` anchors the TTL at the first hit of a window, so a sustained
    flood never extends the window.
    """

    def __init__(self, client) -> None:
        self._client = client

    def hit(self, key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]:
        pipe = self._client.pipeline()
        pipe.incr(key)
        pipe.expire(key, window_seconds, nx=True)
        try:
            count = int(pipe.execute()[0])
        except RedisError:
            raise limiter_unavailable() from None
        return count <= limit, count

    def count(self, key: str) -> int:
        try:
            return int(self._client.get(key) or 0)
        except RedisError:
            raise limiter_unavailable() from None


class InMemoryRateLimitStore:
    """In-process fixed-window counter for dev/test (no Redis required)."""

    def __init__(self) -> None:
        self._buckets: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            count, reset_at = self._buckets.get(key, (0, now + window_seconds))
            if now >= reset_at:
                count, reset_at = 0, now + window_seconds
            count += 1
            self._buckets[key] = (count, reset_at)
        return count <= limit, count

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()

    def count(self, key: str) -> int:
        with self._lock:
            count, reset_at = self._buckets.get(key, (0, 0))
            return count if time.monotonic() < reset_at else 0


@lru_cache(maxsize=1)
def get_rate_limit_store() -> RateLimitStore:
    settings = get_settings()
    if settings.redis_url:
        return RedisRateLimitStore(short_timeout_redis(settings.redis_url))
    return InMemoryRateLimitStore()


def client_ip(request: Request) -> str:
    """The caller's IP from only an explicitly configured proxy position."""
    trusted_proxy_hops = get_settings().trusted_proxy_hops
    if trusted_proxy_hops >= 1:
        forwarded = request.headers.get("x-forwarded-for")
        forwarded_hops = (
            [entry.strip() for entry in forwarded.split(",") if entry.strip()]
            if forwarded
            else []
        )
        if len(forwarded_hops) >= trusted_proxy_hops:
            return forwarded_hops[-trusted_proxy_hops]
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def assessment_public_rate_limit() -> int:
    return get_settings().assessment_public_rate_limit


def rate_limit(
    bucket: str,
    *,
    limit: int | Callable[[], int],
    window_seconds: int,
):
    """FastAPI dependency that throttles a route per client IP.

    Raises ``429`` with a ``Retry-After`` header once the window limit is hit.
    """

    def _dependency(request: Request) -> None:
        store = get_rate_limit_store()
        key = f"ratelimit:{bucket}:{client_ip(request)}"
        resolved_limit = limit() if callable(limit) else limit
        allowed, _count = store.hit(
            key,
            limit=resolved_limit,
            window_seconds=window_seconds,
        )
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded. Please retry later.",
                headers={"Retry-After": str(window_seconds)},
            )

    return _dependency
