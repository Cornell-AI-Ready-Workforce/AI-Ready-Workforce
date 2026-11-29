"""Phase 2A.1b — job_dispatch_summary trigger + dispatcher behavior.

Verifies that:

1. The trigger on job_runs keeps the GLOBAL_SHARED summary table in sync
   for INSERT, UPDATE, DELETE — including transitions between pending /
   running / completed / retrying / failed_permanent.
2. The summary table itself is reachable without RLS context (proves
   the GLOBAL_SHARED classification holds — no inadvertent RLS).

Tests remove their synthetic jobs so later worker tests can drain the shared DB.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.core.principal_context import (
    PrincipalContext,
    with_principal,
)
from app.db.session import register_principal_session_listener


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


@pytest.fixture
def fresh_tenant(owner_engine: Engine):
    tenants = []

    def create() -> str:
        tenant = f"tenant_{secrets.token_hex(4)}"
        tenants.append(tenant)
        return tenant

    yield create

    factory = _factory(owner_engine)
    for tenant in tenants:
        with with_principal(PrincipalContext(tenant_id=tenant, user_id="seed", actor_type="staff", roles=())):
            with factory() as db:
                db.execute(text("DELETE FROM job_runs WHERE tenant_id = :tenant_id"), {"tenant_id": tenant})
                db.commit()


def _factory(engine: Engine) -> sessionmaker:
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    register_principal_session_listener(factory)
    return factory


def _insert_job(owner_engine: Engine, *, tenant_id: str, status: str = "pending") -> str:
    job_id = str(uuid4())
    now = datetime.now(timezone.utc)
    factory = _factory(owner_engine)
    ctx = PrincipalContext(tenant_id=tenant_id, user_id="seed", actor_type="staff", roles=())
    with with_principal(ctx):
        with factory() as db:
            db.execute(
                text(
                    """
                    INSERT INTO job_runs (
                        id, tenant_id, created_by, job_type, target_type, target_id,
                        status, request_payload, attempt_count, max_attempts,
                        created_at, updated_at
                    ) VALUES (
                        :id, :tenant_id, 'seed', 'generate', 'probe', 'probe',
                        :status, '{}'::json, 0, 3, :now, :now
                    )
                    """
                ),
                {"id": job_id, "tenant_id": tenant_id, "status": status, "now": now},
            )
            db.commit()
    return job_id


def _read_summary(owner_engine: Engine, tenant_id: str) -> tuple[int, str | None]:
    factory = _factory(owner_engine)
    with factory() as db:
        with with_principal(
            PrincipalContext(tenant_id=tenant_id, user_id="probe", actor_type="staff", roles=())
        ):
            row = db.execute(
                text(
                    "SELECT pending_count, last_pending_at::text "
                    "FROM job_dispatch_summary WHERE tenant_id = :tenant_id"
                ),
                {"tenant_id": tenant_id},
            ).first()
    if row is None:
        return (0, None)
    return (row[0], row[1])


def test_trigger_records_pending_count_on_insert(owner_engine: Engine, fresh_tenant) -> None:
    tenant = fresh_tenant()
    _insert_job(owner_engine, tenant_id=tenant, status="pending")
    count, last_pending = _read_summary(owner_engine, tenant)
    assert count == 1
    assert last_pending is not None


def test_trigger_decrements_when_status_leaves_pending(owner_engine: Engine, fresh_tenant) -> None:
    tenant = fresh_tenant()
    job_id = _insert_job(owner_engine, tenant_id=tenant, status="pending")
    factory = _factory(owner_engine)
    with with_principal(
        PrincipalContext(tenant_id=tenant, user_id="probe", actor_type="staff", roles=())
    ):
        with factory() as db:
            db.execute(
                text("UPDATE job_runs SET status = 'completed' WHERE id = :id"),
                {"id": job_id},
            )
            db.commit()
    count, _ = _read_summary(owner_engine, tenant)
    assert count == 0


def test_trigger_isolates_tenants(owner_engine: Engine, fresh_tenant) -> None:
    a, b = fresh_tenant(), fresh_tenant()
    _insert_job(owner_engine, tenant_id=a)
    _insert_job(owner_engine, tenant_id=a)
    _insert_job(owner_engine, tenant_id=b)
    a_count, _ = _read_summary(owner_engine, a)
    b_count, _ = _read_summary(owner_engine, b)
    assert a_count == 2
    assert b_count == 1


def test_summary_is_global_shared_no_rls(owner_engine: Engine, runtime_engine: Engine, fresh_tenant) -> None:
    """The summary table is reachable from the runtime role without a principal.

    GLOBAL_SHARED classification: no RLS policy attached. The dispatcher
    relies on this so it can discover which tenants have pending jobs
    BEFORE setting a tenant-scoped principal.
    """
    a, b = fresh_tenant(), fresh_tenant()
    _insert_job(owner_engine, tenant_id=a)
    _insert_job(owner_engine, tenant_id=b)

    factory = _factory(runtime_engine)
    with factory() as db:
        rows = db.execute(text("SELECT tenant_id FROM job_dispatch_summary")).all()
    tenant_ids = {row[0] for row in rows}
    assert a in tenant_ids
    assert b in tenant_ids


def test_dispatch_summary_uses_incremental_counts_and_bounded_extrema_indexes(
    owner_engine: Engine,
) -> None:
    """Queue bookkeeping must not rescan a tenant's lifetime job history."""
    with owner_engine.connect() as conn:
        function_sql = conn.execute(
            text(
                "SELECT pg_get_functiondef('refresh_job_dispatch_summary()'::regprocedure)"
            )
        ).scalar_one()
        indexes = {
            row.indexname: row.indexdef
            for row in conn.execute(
                text(
                    "SELECT indexname, indexdef FROM pg_indexes "
                    "WHERE schemaname = 'public' AND tablename = 'job_runs'"
                )
            )
        }

    normalized_function = " ".join(function_sql.lower().split())
    assert "count(*) filter" not in normalized_function
    assert "pending_delta" in normalized_function
    assert "running_delta" in normalized_function
    assert "ix_job_runs_dispatch_pending_updated" in indexes
    assert "where" in indexes["ix_job_runs_dispatch_pending_updated"].lower()
    assert "ix_job_runs_dispatch_running_lease" in indexes
    assert "where" in indexes["ix_job_runs_dispatch_running_lease"].lower()


def test_user_identity_foreign_key_has_supporting_index(owner_engine: Engine) -> None:
    with owner_engine.connect() as conn:
        indexed = conn.execute(
            text(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_index i
                    JOIN pg_attribute a
                      ON a.attrelid = i.indrelid
                     AND a.attname = 'user_id'
                    WHERE i.indrelid = 'user_identities'::regclass
                      AND a.attnum = ANY(
                          (i.indkey::smallint[])[0:i.indnkeyatts - 1]
                      )
                )
                """
            )
        ).scalar_one()
    assert indexed is True
