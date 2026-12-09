"""Recompute stale summaries on both supported rollout paths."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import text

from job_rollout_fixtures import migration_owner, seed_job
from rubric_backfill_fixtures import plane
from scripts.apply_schema_one_shot import apply_schema_one_shot

__all__ = ["plane"]

QUERY_INDEXES = "20261202_0001_query_indexes"
ATTEMPT_RULES = "20261209_0002_job_attempt_rules"
DISPATCH_REPAIR = "20261209_0003_dispatch_summary"


@pytest.mark.parametrize("deployment", ["alembic", "one_shot"])
def test_dispatch_upgrade_recomputes_every_existing_summary(plane, deployment):
    command.upgrade(plane.cfg, ATTEMPT_RULES)
    now = datetime.now(timezone.utc)
    earliest = now - timedelta(seconds=1)
    tenant, empty = (uuid4().hex for _ in range(2))
    with plane.engine.begin() as conn:
        definition = text("SELECT pg_get_functiondef('refresh_job_dispatch_summary()'::regprocedure)")
        predecessor_trigger = conn.scalar(definition)
        seed_job(conn, tenant, "pending", now)
        seed_job(conn, tenant, "retrying", now - timedelta(hours=1))
        seed_job(conn, tenant, "running", now, earliest)
        seed_job(conn, tenant, "running", now, now + timedelta(minutes=5))
        seed_job(conn, tenant, "completed", now, earliest - timedelta(hours=1))
        seed_job(conn, empty, "completed", now)
        conn.execute(text("""
            UPDATE job_dispatch_summary SET pending_count = 99, running_count = 99,
                last_pending_at = NULL, earliest_lease_expires_at = NULL
        """))

    if deployment == "alembic":
        command.upgrade(plane.cfg, DISPATCH_REPAIR)
    else:
        with migration_owner(plane, ("job_runs", "job_dispatch_summary"), owns_dispatch_function=True) as owner_url:
            apply_schema_one_shot(database_url=owner_url, filename="job-dispatch-summary-lock.sql")

    with plane.engine.connect() as conn:
        states = {
            row[0]: tuple(row[1:])
            for row in conn.execute(text("""
                SELECT tenant_id, pending_count, running_count, last_pending_at, earliest_lease_expires_at
                FROM job_dispatch_summary
            """))
        }
        assert states == {tenant: (2, 2, now, earliest), empty: (0, 0, None, None)}
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == DISPATCH_REPAIR

    if deployment == "one_shot":
        with migration_owner(plane, ("job_runs", "job_dispatch_summary"), owns_dispatch_function=True) as owner_url:
            apply_schema_one_shot(database_url=owner_url, filename="job-dispatch-summary-reverse.sql")
        with plane.engine.connect() as conn:
            assert conn.scalar(definition) == predecessor_trigger
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == ATTEMPT_RULES

    command.downgrade(plane.cfg, QUERY_INDEXES)
    with plane.engine.connect() as conn:
        assert conn.scalar(definition) == predecessor_trigger
        assert conn.scalar(text("SELECT to_regclass('uq_job_attempts_tenant_job_number')")) is None
        assert conn.scalar(text("SELECT to_regclass('uq_job_attempts_one_running')")) is None
        assert conn.scalar(text("SELECT count(*) FROM pg_constraint WHERE conname IN "
                                "('ck_sessions_status', 'ck_job_runs_status', 'ck_job_attempts_status')")) == 0
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == QUERY_INDEXES
