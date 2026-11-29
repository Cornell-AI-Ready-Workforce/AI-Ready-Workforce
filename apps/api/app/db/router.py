"""Per-tenant database router (Phase 2B.5).

Tenants on ``isolation_tier='shared'`` (the default, all tenants today)
keep using the platform-wide engine in :mod:`app.db.session`. Tenants
flipped to ``isolation_tier='isolated_data'`` are routed to their own
SQLAlchemy engine, built lazily from
``tenant_databases.connection_url`` and cached on first use.

Tenant-owned persistence should route through
:func:`get_session_for_tenant` / :func:`get_session_for_current_tenant`.
Global-shared registries (tenant config, domains, analytics aggregates,
worker heartbeat, and migration source reads) continue to use the shared
engine explicitly.
"""

from __future__ import annotations

from collections import OrderedDict
from threading import Lock
from typing import TYPE_CHECKING

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


class TenantRoutingError(RuntimeError):
    """Raised when a tenant cannot be routed to a usable engine."""


_engine_cache: OrderedDict[str, tuple[str, Engine]] = OrderedDict()
_sessionmaker_cache: dict[int, sessionmaker] = {}
_cache_lock = Lock()


def clear_engine_cache() -> None:
    """Drop every cached engine. Used by tests; safe in production."""
    from app.db.tenant_config import clear_tenant_isolation_cache

    clear_tenant_isolation_cache()
    with _cache_lock:
        for _, engine in _engine_cache.values():
            try:
                engine.dispose()
            except Exception:  # pragma: no cover — best-effort
                pass
        _engine_cache.clear()
        _sessionmaker_cache.clear()


def _build_engine(connection_url: str) -> Engine:
    from app.core.telemetry import instrument_database
    from app.db.session import database_engine_kwargs

    engine = create_engine(
        connection_url,
        **database_engine_kwargs(connection_url),
    )
    # Isolated-tier SQLite engines must enforce declared FKs too (WS10 A3
    # finding P2) — same as the shared engine in app.db.session.
    from app.db.session import enable_sqlite_foreign_keys

    enable_sqlite_foreign_keys(engine)
    instrument_database(engine)
    return engine


def _is_isolated(tenant_id: str) -> bool:
    # Local import: tenant_config -> store -> SQLAlchemy session at module
    # load risks a cycle, especially during tests that touch the db before
    # services finish importing.
    from app.db.tenant_config import get_tenant_isolation_tier

    return get_tenant_isolation_tier(tenant_id) == "isolated_data"


def _connection_url_for(tenant_id: str) -> str:
    from app.repositories.store import store

    row = store.tenant_databases.get(tenant_id)
    if row is None:
        raise TenantRoutingError(
            f"tenant {tenant_id!r} is on isolated_data tier but has no "
            "tenant_databases row"
        )
    url = row.get("connection_url") if isinstance(row, dict) else getattr(
        row, "connection_url", None
    )
    if not isinstance(url, str) or not url:
        raise TenantRoutingError(
            f"tenant {tenant_id!r} has an empty connection_url"
        )
    return url


def get_engine_for_tenant(tenant_id: str) -> Engine:
    """Return the engine that operational queries for ``tenant_id`` should hit.

    Shared-tier tenants get the platform-wide engine; isolated-data
    tenants get a per-tenant engine pulled from the registry. The
    isolated engine is cached on the (tenant_id, connection_url) pair
    so repeat calls don't reconstruct.
    """
    if not _is_isolated(tenant_id):
        from app.db.session import engine as shared_engine

        return shared_engine

    url = _connection_url_for(tenant_id)
    with _cache_lock:
        cached = _engine_cache.get(tenant_id)
        if cached is not None and cached[0] == url:
            _engine_cache.move_to_end(tenant_id)
            return cached[1]
        if cached is not None:
            _, stale_engine = _engine_cache.pop(tenant_id)
            _sessionmaker_cache.pop(id(stale_engine), None)
            stale_engine.dispose()

        engine = _build_engine(url)
        if engine.dialect.name == "sqlite":
            # SQLite isolated DBs are test/dev fixtures. Production Postgres
            # isolated DBs must be migrated with Alembic before routing.
            from app.db.base import Base

            Base.metadata.create_all(engine)
        from app.core.config import get_settings

        cache_limit = get_settings().database_isolated_engine_cache_size
        while len(_engine_cache) >= cache_limit:
            _, (_, evicted_engine) = _engine_cache.popitem(last=False)
            _sessionmaker_cache.pop(id(evicted_engine), None)
            evicted_engine.dispose()
        _engine_cache[tenant_id] = (url, engine)
        return engine


def _sessionmaker_for(engine: Engine) -> sessionmaker:
    key = id(engine)
    with _cache_lock:
        sm = _sessionmaker_cache.get(key)
        if sm is not None:
            return sm
        sm = sessionmaker(
            bind=engine, autoflush=False, autocommit=False, future=True
        )
        # Reuse the same after_begin GUC listener as the shared engine so
        # RLS keeps working on Postgres in the isolated-data case.
        from app.db.session import register_principal_session_listener

        register_principal_session_listener(sm)
        _sessionmaker_cache[key] = sm
        return sm


def get_session_for_tenant(tenant_id: str) -> "Session":
    """Open a SQLAlchemy session bound to the right engine for ``tenant_id``.

    Caller is responsible for closing — the returned session supports
    the standard context-manager protocol.
    """
    engine = get_engine_for_tenant(tenant_id)
    return _sessionmaker_for(engine)()


def get_session_for_current_tenant() -> "Session":
    """Open a session for the tenant in the current ``PrincipalContext``.

    The drop-in replacement for direct shared-engine session creation at every call site
    that touches TENANT_OWNED data: it consults the verified principal
    from the request-scoped context and routes to the right engine.

    Falls back to the shared engine when no principal is set so jobs
    that legitimately operate platform-wide (e.g. the worker
    dispatcher's ``list_tenants_with_pending_jobs`` against the
    GLOBAL_SHARED ``job_dispatch_summary`` table) keep working. Code
    that must NOT silently fall back should use
    ``get_session_for_tenant`` with an explicit tenant_id instead.
    """
    from app.core.principal_context import PrincipalContext, get_current_principal

    principal = get_current_principal()
    if principal is None:
        from app.db.session import engine as shared_engine

        return _sessionmaker_for(shared_engine)()
    if not isinstance(principal, PrincipalContext):
        raise TenantRoutingError(
            "tenant-owned session requires a tenant-bound principal"
        )
    return get_session_for_tenant(principal.tenant_id)
