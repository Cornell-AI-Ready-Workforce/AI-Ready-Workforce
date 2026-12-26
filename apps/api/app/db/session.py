from __future__ import annotations

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.telemetry import TelemetryQueuePool, instrument_database
from app.core.principal_context import PlatformOperatorContext, PrincipalContext, get_current_principal
from app.core.request_context import poll_database_work

settings = get_settings()


def database_engine_kwargs(
    connection_url: str,
    *,
    settings=None,
) -> dict:
    """Return the bounded runtime-engine policy for shared and isolated DBs."""
    resolved = settings or get_settings()
    engine_kwargs: dict = {"future": True, "pool_pre_ping": True}
    if connection_url.startswith("sqlite"):
        engine_kwargs["connect_args"] = {"check_same_thread": False}
        return engine_kwargs

    if connection_url.startswith("postgresql"):
        engine_kwargs.update(
            poolclass=TelemetryQueuePool,
            pool_size=resolved.database_pool_size,
            max_overflow=resolved.database_max_overflow,
            pool_timeout=resolved.database_pool_timeout_seconds,
            pool_recycle=resolved.database_pool_recycle_seconds,
            connect_args={
                "application_name": resolved.database_application_name,
                # Without these a silent network loss holds a request and its pool slot for many minutes.
                # The limit is above statement_timeout: Linux also closes a connection when more
                # rows wait to be sent and one slow statement keeps the server from reading them.
                "connect_timeout": 5,
                "keepalives_idle": 30,
                "keepalives_interval": 10,
                "keepalives_count": 3,
                "tcp_user_timeout": resolved.database_statement_timeout_ms + 5_000,
                "options": " ".join(
                    (
                        f"-c statement_timeout={resolved.database_statement_timeout_ms}",
                        f"-c lock_timeout={resolved.database_lock_timeout_ms}",
                        "-c idle_in_transaction_session_timeout="
                        f"{resolved.database_idle_transaction_timeout_ms}",
                        # PostgreSQL compiles a statement again on each run, and a cost
                        # estimate starts it. That adds about 0.7 s to reads of a few milliseconds.
                        "-c jit=off",
                    )
                ),
            },
        )
    return engine_kwargs


engine = create_engine(
    settings.database_url,
    **database_engine_kwargs(settings.database_url, settings=settings),
)
instrument_database(engine)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def enable_sqlite_foreign_keys(target_engine) -> None:
    """Enforce declared foreign keys on SQLite (dev/test) engines.

    SQLite defaults to ``PRAGMA foreign_keys=OFF``, so the composite
    result->run FK (and every other declared FK) is silent on SQLite even
    though ``create_all`` emits it. Enforcement matches Postgres and stops
    fixtures from committing dangling references. Idempotent: the ``connect``
    listener is attached once per engine.
    """
    if target_engine.dialect.name != "sqlite":
        return
    if getattr(target_engine, "_aiw_sqlite_fk_listener", False):
        return

    @event.listens_for(target_engine, "connect")
    def _set_sqlite_fk_pragma(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    target_engine._aiw_sqlite_fk_listener = True


enable_sqlite_foreign_keys(engine)


# Phase 2A.1 — RLS GUC wire-up
# ---------------------------------------------------------------------------
#
# Every Postgres transaction issues
#   SELECT set_config('app.current_tenant_id', :v, true)
# at ``after_begin`` — but only when a verified PrincipalContext is present
# in the ContextVar. When no principal is set, we do not call set_config,
# leaving the GUC empty so RLS predicates evaluate NULL and fail closed.
#
# The listener is registered once per sessionmaker. ``register_principal_session_listener``
# is idempotent so test factories can call it without double-attaching.
#
# SQLite no-ops by checking the connection's dialect inside the listener.

_LISTENER_FLAG = "_aiw_principal_listener_registered"


def register_principal_session_listener(factory: sessionmaker) -> None:
    """Attach the after_begin GUC-setter to ``factory`` (idempotent).

    Calling this multiple times for the same factory is a no-op so test
    code that builds custom factories can call it without worrying about
    double-attachment.
    """
    if getattr(factory, _LISTENER_FLAG, False):
        return

    @event.listens_for(factory, "after_begin")
    def _set_principal_guc(session: Session, transaction, connection) -> None:
        # Every transaction in a poll gets the budget, including after commits.
        # Like SET LOCAL, set_config(..., true) resets at transaction end,
        # before this connection returns to another request.
        poll_timeout = poll_database_work.get() and connection.dialect.name == "postgresql"
        timeout_config = "set_config('statement_timeout', '5s', true), " if poll_timeout else ""
        principal = get_current_principal()
        if isinstance(principal, PrincipalContext):
            if connection.dialect.name == "postgresql":
                connection.execute(
                    text("SELECT " + timeout_config + "set_config('app.current_tenant_id', :tenant, true), set_config('app.actor_type', :actor, true)"),
                    {"tenant": principal.tenant_id, "actor": principal.actor_type},
                )
            if principal.shared_tier_only:
                from app.db.tenant_config import require_shared_tier

                # Launch uses several short transactions. Each must check and
                # lock the tier on its own connection before reading or writing.
                require_shared_tier(connection, principal.tenant_id, write=True)
        elif isinstance(principal, PlatformOperatorContext) and connection.dialect.name == "postgresql":
            connection.execute(text("SELECT " + timeout_config + "set_config('app.actor_type', :actor, true)"), {"actor": principal.actor_type})
        elif poll_timeout:
            connection.execute(text("SELECT set_config('statement_timeout', '5s', true)"))

    setattr(factory, _LISTENER_FLAG, True)


# Register on the production session factory at import time.
register_principal_session_listener(SessionLocal)
