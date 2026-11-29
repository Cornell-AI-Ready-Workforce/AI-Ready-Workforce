"""orphan-job-attempts.sql gives the same result as a role that forced RLS binds and as a superuser.

The test runs in one owner transaction that ends in ROLLBACK, so no seeded row outlives it.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine, make_url

from tests.rubric_backfill_fixtures import Seed

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]
ONE_SHOT = Path(__file__).resolve().parents[3] / "deploy/aws/one-shots/orphan-job-attempts.sql"
STATES = text("SELECT id, status, error_code FROM job_attempts WHERE id IN :ids").bindparams(
    bindparam("ids", expanding=True))


def _job(conn, tenant: str, status: str, attempts: list[str]) -> list[str]:
    job_id, now, ids = str(uuid4()), datetime.now(timezone.utc), []
    conn.execute(text("""INSERT INTO job_runs (id, tenant_id, created_by, job_type, target_type, target_id, status,
        request_payload, attempt_count, max_attempts, created_at, updated_at) VALUES (:id, :tenant, 'staff', 'generate',
        'session', 'c', :status, '{}'::json, :count, 3, :now, :now)"""),
        {"id": job_id, "tenant": tenant, "status": status, "count": len(attempts), "now": now})
    for number, attempt in enumerate(attempts, 1):
        ids.append(str(uuid4()))
        conn.execute(text("""INSERT INTO job_attempts (id, tenant_id, job_id, attempt_no, status, started_at)
            VALUES (:id, :tenant, :job, :number, :status, :now)"""),
            {"id": ids[-1], "tenant": tenant, "job": job_id, "number": number, "status": attempt, "now": now})
    return ids


def _run(conn, body: str, ids: list[str]) -> tuple[list[str], dict[str, tuple]]:
    """Run the body in a savepoint and roll it back; return its NOTICE lines and the seeded attempt states."""
    received: list[str] = []

    def handler(diagnostic) -> None:
        received.append(diagnostic.message_primary)

    driver = conn.connection.driver_connection
    driver.add_notice_handler(handler)
    savepoint = conn.begin_nested()
    try:
        conn.exec_driver_sql(body)
        # Read as the owner; the savepoint rollback restores the role.
        conn.exec_driver_sql("RESET ROLE")
        states = {row[0]: tuple(row[1:]) for row in conn.execute(STATES, {"ids": ids})}
    finally:
        savepoint.rollback()
        driver.remove_notice_handler(handler)
    return received, states


def test_one_shot_matches_under_forced_rls_and_leaves_a_tenant_no_registry_names(
    owner_engine: Engine, runtime_role_url: str
) -> None:
    runtime_role = make_url(runtime_role_url).username
    tenant_a, tenant_b, outside = (f"tenant_orphan_{uuid4().hex[:8]}" for _ in range(3))
    body = ONE_SHOT.read_text().split("BEGIN;\n", 1)[1].rsplit("COMMIT;", 1)[0]
    with owner_engine.connect() as conn:
        with conn.begin() as transaction:
            seed = Seed(conn)
            seed.org(tenant_a)
            orphan_a = _job(conn, tenant_a, "completed", ["running", "completed"])[0]
            open_a = _job(conn, tenant_a, "running", ["running"])[0]
            # tenant_b has jobs only: job_dispatch_summary names it.
            orphans_b = _job(conn, tenant_b, "failed_permanent", ["running", "running", "failed"])[:2]
            # The documented limit: a tenant that no registry names is not reached and not counted.
            orphan_outside = _job(conn, outside, "completed", ["running", "completed"])[0]
            conn.execute(text("DELETE FROM job_dispatch_summary WHERE tenant_id = :t"), {"t": outside})
            ids = [orphan_a, open_a, *orphans_b, orphan_outside]

            as_superuser = _run(conn, body, ids)
            conn.exec_driver_sql(f'SET LOCAL ROLE "{runtime_role}"')
            assert conn.scalar(text("SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user")) is False
            as_runtime = _run(conn, body, ids)
            transaction.rollback()

    assert as_runtime == as_superuser
    lines, states = as_runtime
    closed = ("interrupted", "lease_expired")
    assert states == {orphan_a: closed, orphans_b[0]: closed, orphans_b[1]: closed, open_a: ("running", None),
                      orphan_outside: ("running", None)}
    assert lines[-1].startswith("orphan-job-attempts: after: running attempts on completed or failed_permanent jobs 0 in the ")
    assert not [line for line in lines if any(value in line for value in (tenant_a, tenant_b, outside, *ids))]
