"""Keep old completions out of queue metrics, including generic prepared plans."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, event, text

from app.db.session import engine
from app.services import jobs
from scripts.scale_plans import explain_statement, nodes, peak_node_work
from tests.job_rollout_fixtures import seed_job


@pytest.mark.parametrize("tenants", [1, 100])
def test_queue_metrics_use_partial_indexes_with_completion_history(client, monkeypatch, tenants):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(jobs, "_now", lambda: now)
    tenant = "tenant_a"
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO job_runs (id, tenant_id, created_by, job_type, target_type, target_id,
                                  status, request_payload, attempt_count, max_attempts, created_at, updated_at)
            SELECT gen_random_uuid(),
                   CASE WHEN n % :tenants = 0 THEN 'tenant_a' ELSE 'other-' || (n % :tenants) END,
                   'seed', 'generate', 'probe', 'probe',
                   CASE WHEN n % 7 <> 0 OR n % :tenants = 0 THEN 'completed'
                        WHEN n % 2 = 0 THEN 'pending' ELSE 'running' END,
                   '{}', 1, 3, now() - interval '2 days', now() - interval '1 day'
            FROM generate_series(1, 12000) n
        """), {"tenants": tenants})
    # Old completed pages are all-visible. Recent writes must still hit the heap.
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("VACUUM ANALYZE job_runs"))
    with engine.begin() as conn:
        for status in ("pending", "retrying", "running", "failed_permanent", "completed"):
            seed_job(conn, tenant, status, now - timedelta(minutes=10))
        seed_job(conn, tenant, "failed_permanent", now - timedelta(days=1))
        seed_job(conn, tenant, "failed_permanent", now - timedelta(minutes=1))
        seed_job(conn, "tenant_b", "completed", now)
        conn.execute(text("UPDATE job_runs SET lease_owner='worker' WHERE status='running' AND tenant_id='tenant_a'"))
        conn.execute(text("ANALYZE job_runs"))

    reads = []

    def capture(conn, cursor, statement, parameters, context, many):
        if "job_runs" in statement:
            reads.append({"sql": statement, "parameters": parameters, "settings": {}})

    event.listen(engine, "before_cursor_execute", capture)
    try:
        metrics = jobs.get_queue_runtime_metrics(tenant)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert metrics["queue_backlog_count"] == 2
    assert metrics["queue_retrying_count"] == 1
    assert metrics["queue_oldest_pending_age_seconds"] == 600
    assert metrics["queue_inflight_leased_count"] == 1
    assert metrics["queue_failed_permanent_count"] == 3
    assert metrics["queue_failed_permanent_recent_count"] == 2
    assert metrics["queue_failed_permanent_unrecovered_recent_count"] == 1
    assert metrics["queue_completed_recent_count"] == 1
    for generic in (False, True):
        plans = [explain_statement(engine, read, generic=generic)["Plan"] for read in reads]
        scans = [node for plan in plans for node in nodes(plan)]
        assert max(peak_node_work(plan) for plan in plans) < 100
        indexes = {node.get("Index Name") for node in scans}
        assert "ix_job_runs_queue_completed" in indexes
        # For one tenant PostgreSQL can use the status index for the six active and failed rows.
        if tenants > 1:
            assert "ix_job_runs_dispatch_pending_updated" in indexes
            assert "ix_job_runs_queue_failures" in indexes


def test_completion_window_uses_index_before_first_vacuum():
    from app.services.job_metric_reads import queue_metrics_statement
    from tests.job_rollout_fixtures import census_database, migration_owner

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=2)
    with census_database(engine.url, "head") as plane:
        # Use a fresh table so no other test or background vacuum can mark pages all-visible.
        with plane.engine.begin() as conn:
            conn.execute(text("ALTER TABLE job_runs SET (autovacuum_enabled = false)"))
        # Commit in batches so the dispatch trigger can reuse the tenant summary row's space.
        history = text("""
            INSERT INTO job_runs (id, tenant_id, created_by, job_type, target_type, target_id,
                                  status, request_payload, attempt_count, max_attempts,
                                  created_at, updated_at, completed_at)
            SELECT gen_random_uuid(), 'tenant_a', 'seed', 'generate', 'probe', 'probe',
                   'completed', '{}', 1, 3, now() - interval '2 days',
                   CASE WHEN n <= 50 THEN now() ELSE now() - interval '1 day' END,
                   CASE WHEN n % 2 = 0 AND n <= 40 THEN now()
                        WHEN n > 40 AND (n <= 50 OR n % 2 = 0) THEN now() - interval '1 day' END
            FROM generate_series(CAST(:first AS integer), CAST(:last AS integer)) n
        """)
        for first in range(1, 100001, 1000):
            with plane.engine.begin() as conn:
                conn.execute(history, {"first": first, "last": first + 999})
        with plane.engine.begin() as conn:
            conn.execute(text("ANALYZE job_runs"))
            assert conn.scalar(text("SELECT relallvisible FROM pg_class WHERE oid = 'job_runs'::regclass")) == 0

        statement = queue_metrics_statement("tenant_a", jobs.SUPPORTED_JOB_TYPES, cutoff, cutoff)
        compiled = statement.compile(plane.engine, compile_kwargs={"render_postcompile": True})
        read = {"sql": str(compiled), "parameters": compiled.params,
                "settings": {"app.current_tenant_id": "tenant_a"}}
        with migration_owner(plane, ["job_runs"]) as url:
            scoped = create_engine(url)
            try:
                with scoped.connect() as conn:
                    conn.execute(text("SELECT set_config('app.current_tenant_id', 'tenant_a', true)"))
                    assert conn.execute(statement).one().recent_completion_count == 40
                for generic in (False, True):
                    plan = explain_statement(scoped, read, generic=generic)["Plan"]
                    assert peak_node_work(plan) == 40, (generic, peak_node_work(plan))
                    assert "ix_job_runs_queue_completed" in {node.get("Index Name") for node in nodes(plan)}
            finally:
                scoped.dispose()
