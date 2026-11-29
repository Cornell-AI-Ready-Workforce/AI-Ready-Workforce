"""Phase 2A.1 step 5 — principal → listener → RLS chain end-to-end.

These tests prove the integrated wire-up:

1. Middleware (or worker dispatcher) sets ``current_principal`` to a verified
   PrincipalContext.
2. The SessionLocal-equivalent (a sessionmaker with the listener attached)
   issues ``SELECT set_config('app.current_tenant_id', ...)`` on every
   transaction begin.
3. RLS policies filter rows so tenant A only sees A's data and tenant B
   only sees B's data — without any explicit per-query tenant filter in
   application code.

Steps 1–4 covered the components individually. This file is the integration
proof: nothing else has to be in the call path for tenant isolation to
hold.

Concurrency / pool-bleed scenarios are also exercised here so a future
regression where the listener fires on the wrong connection is caught.
"""

from __future__ import annotations

from tests_tenancy_postgres.session_rows import insert_session

import threading
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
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


def _factory(engine: Engine) -> sessionmaker:
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    register_principal_session_listener(factory)
    return factory


def _seed_session(owner_engine: Engine, tenant_id: str) -> str:
    """Seed a sessions row using the owner role (which is also FORCE-RLS)."""
    session_id = str(uuid4())
    case_id = str(uuid4())
    task_family_id = str(uuid4())
    now = datetime.now(timezone.utc)
    factory = _factory(owner_engine)
    ctx = PrincipalContext(
        tenant_id=tenant_id, user_id="seed", actor_type="staff", roles=("admin",)
    )
    with with_principal(ctx):
        with factory() as db:
            db.execute(
                text(
                    """
                    INSERT INTO case_specs (
                        id, tenant_id, title, scenario, artifacts, metrics,
                        allowed_tools, simulator_block_ids, simulator_tool_ids,
                        status, version, assessment_format, datasets, parts,
                        blueprint_summary, blueprint_validation, created_at, updated_at
                    ) VALUES (
                        :id, :tenant_id, 'RLS Seed Case', 'Seed scenario',
                        '[]'::json, '[]'::json, '[]'::json, '[]'::json, '[]'::json,
                        'draft', 'v1', 'analysis_simulation', '[]'::json, '[]'::json,
                        '{}'::json, '{}'::json, :now, :now
                    )
                    """
                ),
                {"id": case_id, "tenant_id": tenant_id, "now": now},
            )
            db.execute(
                text(
                    """
                    INSERT INTO task_families (
                        id, tenant_id, case_id, variants, rubric_id, status,
                        template_lifecycle_status, version, generation_diagnostics,
                        scoring_config, validity_review, governance_policy
                    ) VALUES (
                        :id, :tenant_id, :case_id, '[]'::json, 'rubric_seed',
                        'published', 'active', 1, '{}'::json, '{}'::json,
                        '{}'::json, '{}'::json
                    )
                    """
                ),
                {"id": task_family_id, "tenant_id": tenant_id, "case_id": case_id},
            )
            insert_session(db, session_id=session_id, tenant_id=tenant_id,
                           task_family_id=task_family_id, case_id=case_id, now=now, candidate_id='cand_e2e', status='active')
            db.commit()
    return session_id


def _query_visible_session_ids(factory: sessionmaker) -> list[str]:
    with factory() as db:
        return [row[0] for row in db.execute(text("SELECT id FROM sessions")).all()]


def test_principal_drives_rls_for_runtime_role(runtime_engine: Engine, owner_engine: Engine) -> None:
    """The principal contextvar — when set — makes RLS show only that tenant."""
    sid_a = _seed_session(owner_engine, "tenant_alpha")
    sid_b = _seed_session(owner_engine, "tenant_beta")

    factory = _factory(runtime_engine)
    a = PrincipalContext(tenant_id="tenant_alpha", user_id="ua", actor_type="staff", roles=("admin",))
    b = PrincipalContext(tenant_id="tenant_beta", user_id="ub", actor_type="staff", roles=("admin",))

    with with_principal(a):
        ids = _query_visible_session_ids(factory)
        assert sid_a in ids
        assert sid_b not in ids

    with with_principal(b):
        ids = _query_visible_session_ids(factory)
        assert sid_b in ids
        assert sid_a not in ids


def test_no_principal_means_no_visibility(runtime_engine: Engine, owner_engine: Engine) -> None:
    """Without a principal the listener does not call set_config; RLS fails closed."""
    _seed_session(owner_engine, "tenant_alpha")
    factory = _factory(runtime_engine)
    # Make absolutely sure we're starting from no principal in this task.
    token = set_current_principal(None)
    try:
        ids = _query_visible_session_ids(factory)
        assert ids == []
    finally:
        reset_current_principal(token)


def test_stream_slice_rejects_cross_tenant_principal(
    runtime_engine: Engine,
    owner_engine: Engine,
    monkeypatch,
) -> None:
    from app.projections import StreamSliceError, load_stream_slice
    from app.projections import stream as stream_module

    session_id = _seed_session(owner_engine, "tenant_stream_a")
    factory = _factory(runtime_engine)
    monkeypatch.setattr(
        stream_module,
        "get_session_for_tenant",
        lambda _tenant_id: factory(),
    )

    with with_principal(
        PrincipalContext(
            tenant_id="tenant_stream_a",
            user_id="tenant-a-reader",
            actor_type="staff",
            roles=("admin",),
        )
    ):
        assert load_stream_slice(
            session_id,
            tenant_id="tenant_stream_a",
        ).session_id == session_id

    with with_principal(
        PrincipalContext(
            tenant_id="tenant_stream_b",
            user_id="tenant-b-reader",
            actor_type="staff",
            roles=("admin",),
        )
    ):
        with pytest.raises(StreamSliceError, match="^session_not_found$"):
            load_stream_slice(session_id, tenant_id="tenant_stream_a")


def test_pool_bleed_sequence(runtime_engine: Engine, owner_engine: Engine) -> None:
    """Sequential requests on the same factory: A → B → unauth → bad-token."""
    sid_a = _seed_session(owner_engine, "tenant_alpha")
    sid_b = _seed_session(owner_engine, "tenant_beta")

    factory = _factory(runtime_engine)

    # Tenant A
    with with_principal(PrincipalContext(tenant_id="tenant_alpha", user_id="u", actor_type="staff", roles=())):
        ids = _query_visible_session_ids(factory)
        assert sid_a in ids and sid_b not in ids

    # Tenant B
    with with_principal(PrincipalContext(tenant_id="tenant_beta", user_id="u", actor_type="staff", roles=())):
        ids = _query_visible_session_ids(factory)
        assert sid_b in ids and sid_a not in ids

    # Unauthenticated (no principal) — fail closed.
    token = set_current_principal(None)
    try:
        assert _query_visible_session_ids(factory) == []
    finally:
        reset_current_principal(token)

    # "Bad token" simulated as no principal again — same shape (the middleware
    # leaves the contextvar empty in either case).
    token = set_current_principal(None)
    try:
        assert _query_visible_session_ids(factory) == []
    finally:
        reset_current_principal(token)


def test_high_concurrency_thread_isolation(runtime_engine: Engine, owner_engine: Engine) -> None:
    """50 vs 50 concurrent threads must not see each other's tenant rows.

    Threads inherit the parent ContextVar's value at thread creation time,
    so each thread sets its own principal explicitly. This is the same
    discipline the worker dispatcher applies: explicit per-task principal,
    no inheritance.
    """
    sid_a = _seed_session(owner_engine, "tenant_alpha")
    sid_b = _seed_session(owner_engine, "tenant_beta")

    factory = _factory(runtime_engine)

    leaks: list[str] = []

    def runner(tenant: str, expected_visible: str, expected_invisible: str) -> None:
        ctx = PrincipalContext(tenant_id=tenant, user_id="u", actor_type="staff", roles=())
        with with_principal(ctx):
            ids = _query_visible_session_ids(factory)
            if expected_visible not in ids:
                leaks.append(f"{tenant}: missing own row")
            if expected_invisible in ids:
                leaks.append(f"{tenant}: leaked other tenant row")

    threads: list[threading.Thread] = []
    for _ in range(50):
        threads.append(threading.Thread(target=runner, args=("tenant_alpha", sid_a, sid_b)))
        threads.append(threading.Thread(target=runner, args=("tenant_beta", sid_b, sid_a)))

    # Interleave start order randomly-ish.
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not leaks, f"tenant context leaked across threads: {leaks[:5]}"
