"""Phase 2A.1 step 2 — SQLAlchemy after_begin listener sets the RLS GUC.

These tests run only when Postgres is reachable (the harness fixtures
guard this). They prove that:

* When a PrincipalContext is set, the listener issues
  ``SELECT set_config('app.current_tenant_id', :v, true)`` inside the new
  transaction, so RLS policies see the tenant.
* When no PrincipalContext is set, the listener does NOT issue ``set_config``.
  The GUC remains empty, RLS predicates evaluate NULL, and protected
  queries fail closed.
* The listener is registered exactly once across imports.
* Sequential transactions on the same connection don't leak the GUC —
  ``set_config(..., true)`` is transaction-scoped, and the listener fires
  on every ``begin``.

Side note: the SQLite suite verifies the listener is a no-op on non-Postgres
by virtue of every existing test continuing to pass.
"""

from __future__ import annotations

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.core.principal_context import (
    PrincipalContext,
    set_current_principal,
    reset_current_principal,
    with_principal,
)
from app.db.session import register_principal_session_listener


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def _make_session_factory(engine: Engine) -> sessionmaker:
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    register_principal_session_listener(factory)
    return factory


def _read_guc(db) -> str | None:
    """Return current_setting('app.current_tenant_id', true) — '' or NULL."""
    row = db.execute(
        text("SELECT current_setting('app.current_tenant_id', true)")
    ).scalar()
    return row


def test_listener_sets_guc_when_principal_present(runtime_engine: Engine) -> None:
    factory = _make_session_factory(runtime_engine)
    ctx = PrincipalContext(
        tenant_id="tenant_alpha", user_id="u1", actor_type="staff", roles=("admin",)
    )
    with with_principal(ctx):
        with factory() as db:
            assert _read_guc(db) == "tenant_alpha"


def test_listener_omits_set_config_when_principal_is_none(runtime_engine: Engine) -> None:
    """No principal → no set_config → GUC stays empty (fail closed)."""
    factory = _make_session_factory(runtime_engine)
    with factory() as db:
        # current_setting(..., true) returns '' for an unset GUC.
        assert _read_guc(db) in ("", None)


def test_listener_isolates_principals_across_sessions(runtime_engine: Engine) -> None:
    factory = _make_session_factory(runtime_engine)
    ctx_a = PrincipalContext(tenant_id="tenant_a", user_id="ua", actor_type="staff", roles=())
    ctx_b = PrincipalContext(tenant_id="tenant_b", user_id="ub", actor_type="staff", roles=())

    with with_principal(ctx_a):
        with factory() as db:
            assert _read_guc(db) == "tenant_a"
    with with_principal(ctx_b):
        with factory() as db:
            assert _read_guc(db) == "tenant_b"
    # Outside any principal block — fail closed again.
    with factory() as db:
        assert _read_guc(db) in ("", None)


def test_listener_does_not_double_register(runtime_engine: Engine) -> None:
    """Calling register_principal_session_listener twice attaches one listener."""
    factory = sessionmaker(bind=runtime_engine, future=True)
    register_principal_session_listener(factory)
    register_principal_session_listener(factory)

    # Filter to listeners we registered against this factory class.
    # The simpler invariant: re-registering does not multiply the set_config
    # calls. We assert by counting set_config invocations — a second
    # registration would issue it twice.
    ctx = PrincipalContext(tenant_id="tenant_a", user_id="u", actor_type="staff", roles=())
    queries: list[str] = []

    @event.listens_for(runtime_engine, "before_cursor_execute")
    def _capture(conn, cursor, statement, parameters, context, executemany):
        if "set_config" in statement:
            queries.append(statement)

    try:
        with with_principal(ctx):
            with factory() as db:
                _read_guc(db)  # forces a transaction
        # Exactly one set_config per transaction begin, regardless of double-register.
        assert len([q for q in queries if "set_config" in q]) == 1
    finally:
        event.remove(runtime_engine, "before_cursor_execute", _capture)

def test_principal_set_outside_session_does_not_leak_into_unrelated_session(
    runtime_engine: Engine,
) -> None:
    """A principal set during one transaction must not affect a sibling."""
    factory = _make_session_factory(runtime_engine)
    ctx = PrincipalContext(tenant_id="tenant_alpha", user_id="u", actor_type="staff", roles=())

    token = set_current_principal(ctx)
    try:
        with factory() as db:
            assert _read_guc(db) == "tenant_alpha"
    finally:
        reset_current_principal(token)

    with factory() as db:
        # Reset → no principal → no GUC set.
        assert _read_guc(db) in ("", None)
