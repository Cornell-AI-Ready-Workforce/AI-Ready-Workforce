from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import event, text

from app.core.principal_context import with_principal
from app.db.session import engine
from app.services.job_dispatch import worker_principal_for_tenant

from app.services import job_dispatch, jobs


@pytest.mark.parametrize("history_size", [2000, 20000])
def test_claim_update_has_bounded_input_after_queue_history(client, history_size):
    from scripts.scale_plans import peak_node_work, shared_blocks

    now = datetime.now(timezone.utc)
    job_id = str(uuid4())
    with engine.begin() as conn:
        # History rows are completed, so the dispatch-summary trigger records nothing for them. It still runs
        # two lookups for each row; when their plans use no index, a 20,000-row seed takes about 90 s on CI.
        conn.execute(text("ALTER TABLE job_runs DISABLE TRIGGER job_runs_dispatch_summary_ins"))
        conn.execute(text("""INSERT INTO job_runs
            (id, tenant_id, created_by, job_type, target_type, target_id, status,
             request_payload, attempt_count, max_attempts, created_at, updated_at)
            SELECT gen_random_uuid()::text, 'tenant_a', 'tester', 'memory_reindex',
                   'session', 'history', 'completed', '{}'::json, 0, 3, now(), now()
            FROM generate_series(1, :size)"""), {"size": history_size})
        conn.execute(text("ALTER TABLE job_runs ENABLE TRIGGER job_runs_dispatch_summary_ins"))
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("VACUUM (ANALYZE) job_runs"))
    with engine.begin() as conn:
        # Ready pending rows are not reflected in the table statistics yet.
        # The claim must not scan this status bucket to update its locked row.
        conn.execute(text("""INSERT INTO job_runs
            (id, tenant_id, created_by, job_type, target_type, target_id, status,
             request_payload, attempt_count, max_attempts, created_at, updated_at, next_attempt_at)
            SELECT gen_random_uuid()::text, 'tenant_a', 'tester', 'memory_reindex',
                   'session', 'unanalyzed_pending', 'pending', '{}'::json, 0, 3,
                   :now + interval '1 minute', now(), now() + interval '365 days'
            FROM generate_series(1, :size)"""), {"size": history_size // 20, "now": now})
        conn.execute(text("""INSERT INTO job_runs
            (id, tenant_id, created_by, job_type, target_type, target_id, status,
             request_payload, attempt_count, max_attempts, created_at, updated_at)
            VALUES (:id, 'tenant_a', 'tester', 'memory_reindex', 'session', 'claim',
                    'pending', '{}'::json, 0, 3, :now, :now)"""), {"id": job_id, "now": now})
    captured = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("UPDATE job_runs"):
            captured.append((statement, parameters))

    with with_principal(worker_principal_for_tenant("tenant_a")):
        event.listen(engine, "before_cursor_execute", capture)
        try:
            claim = jobs._claim_next_job(worker_id="plan-test", now=now)
        finally:
            event.remove(engine, "before_cursor_execute", capture)
    assert claim is not None and claim[:2] == ("tenant_a", job_id)
    assert len(captured) == 1
    statement, parameters = captured[0]
    with engine.connect() as conn:
        plan = conn.exec_driver_sql("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + statement, parameters).scalar_one()[0]
    inputs = plan["Plan"]["Plans"]
    assert sum(shared_blocks(node) for node in inputs) <= 8, plan
    assert peak_node_work(plan["Plan"]) <= 1, plan


def test_claim_lost_locked_row_raises_after_one_update(client):
    now = datetime.now(timezone.utc)
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO job_runs
            (id, tenant_id, created_by, job_type, target_type, target_id, status,
             request_payload, attempt_count, max_attempts, created_at, updated_at)
            VALUES (:id, 'tenant_a', 'tester', 'memory_reindex', 'session', 'claim',
                    'pending', '{}'::json, 0, 3, :now, :now)"""), {"id": str(uuid4()), "now": now})
    updates = []

    def suppress_update(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("UPDATE job_runs"):
            updates.append(statement)
            return statement + " AND false", parameters
        return statement, parameters

    with with_principal(worker_principal_for_tenant("tenant_a")):
        event.listen(engine, "before_cursor_execute", suppress_update, retval=True)
        try:
            with pytest.raises(RuntimeError, match="^job_claim_lost_locked_row$"):
                jobs._claim_next_job(worker_id="lost-row-test", now=now)
        finally:
            event.remove(engine, "before_cursor_execute", suppress_update)
    assert len(updates) == 1


def test_postgres_empty_tenant_summary_is_idle_without_unscoped_claim(
    client,
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        job_dispatch,
        "list_tenants_with_pending_jobs",
        lambda: [],
    )

    def unexpected_unscoped_claim(*, worker_id, now):
        raise AssertionError("PostgreSQL dispatch must not lease without a tenant")

    monkeypatch.setattr(jobs, "_claim_next_job", unexpected_unscoped_claim)

    assert jobs.process_jobs_once(worker_id="postgres-dispatch-test") is False


def test_postgres_tenant_summary_failure_propagates(
    client,
    monkeypatch,
) -> None:
    def unavailable_summary() -> list[str]:
        raise RuntimeError("job_dispatch_summary_unavailable")

    monkeypatch.setattr(
        job_dispatch,
        "list_tenants_with_pending_jobs",
        unavailable_summary,
    )

    with pytest.raises(RuntimeError, match="^job_dispatch_summary_unavailable$"):
        jobs.process_jobs_once(worker_id="postgres-dispatch-test")


def test_running_summary_without_a_lease_extremum_stays_due(client) -> None:
    # The summary trigger can commit running_count > 0 with a NULL earliest lease (A-J3 race).
    tenant = f"tenant_summary_{uuid4().hex[:8]}"
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO job_dispatch_summary (tenant_id, pending_count, running_count, updated_at)"
            " VALUES (:t, 0, 1, now())"
        ), {"t": tenant})
    try:
        assert tenant in job_dispatch.list_tenants_with_pending_jobs(limit=None)
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM job_dispatch_summary WHERE tenant_id = :t"), {"t": tenant})
