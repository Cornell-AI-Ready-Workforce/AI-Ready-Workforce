"""Run the release status guards at the real predecessor of the status migration."""

from datetime import datetime, timezone
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from sqlalchemy import text

from job_rollout_fixtures import migration_owner, seed_job
from rubric_backfill_fixtures import plane
from scripts.apply_schema_one_shot import apply_schema_one_shot

__all__ = ["plane"]

QUERY_INDEXES = "20261202_0001_query_indexes"
STATUS_CHECKS = "20261209_0001_job_status_checks"
VERSION = text("SELECT version_num FROM alembic_version")
CHECKS = text("""
    SELECT convalidated FROM pg_constraint
    WHERE conname IN ('ck_sessions_status', 'ck_job_runs_status', 'ck_job_attempts_status')
""")


def test_status_install_refuses_bad_rows_then_validates_and_reverses(plane):
    command.upgrade(plane.cfg, QUERY_INDEXES)
    now = datetime.now(timezone.utc)
    tenant = uuid4().hex
    with plane.engine.begin() as conn:
        job = seed_job(conn, tenant, "pending", now)
        conn.execute(text("""
            INSERT INTO job_attempts (id, tenant_id, job_id, attempt_no, status, started_at)
            VALUES ('legacy', :tenant, :job, 1, 'synthetic-person@example.invalid', :now)
        """), dict(tenant=tenant, job=job, now=now))

    with migration_owner(plane, ("sessions", "job_runs", "job_attempts")) as owner_url:
        with pytest.raises(psycopg.Error) as error:
            apply_schema_one_shot(database_url=owner_url, filename="job-status-checks.sql")
        assert error.value.diag.message_primary == "job-status-checks: invalid statuses sessions 0, job_runs 0, job_attempts 1"
        with plane.engine.begin() as conn:
            assert conn.scalar(VERSION) == QUERY_INDEXES
            assert conn.scalars(CHECKS).all() == []
            # The rejected rollout has not disabled unrelated writes on this legacy row.
            conn.execute(text("UPDATE job_attempts SET started_at=now() WHERE id='legacy'"))
            conn.execute(text("UPDATE job_attempts SET status='interrupted' WHERE id='legacy'"))

        with plane.engine.begin() as conn:
            conn.exec_driver_sql("LOCK TABLE job_attempts IN ACCESS SHARE MODE")
            with pytest.raises((psycopg.errors.LockNotAvailable, psycopg.errors.QueryCanceled)):
                apply_schema_one_shot(database_url=owner_url, filename="job-status-checks.sql")
            assert conn.scalar(VERSION) == QUERY_INDEXES
            assert conn.scalars(CHECKS).all() == [False, False]
        apply_schema_one_shot(database_url=owner_url, filename="job-status-reverse.sql")
        with plane.engine.connect() as conn:
            assert conn.scalars(CHECKS).all() == []

        apply_schema_one_shot(database_url=owner_url, filename="job-status-checks.sql")
        with plane.engine.begin() as conn:
            assert conn.scalar(VERSION) == QUERY_INDEXES
            assert conn.scalars(CHECKS).all() == [False, False, False]
            conn.exec_driver_sql("LOCK TABLE job_attempts IN SHARE UPDATE EXCLUSIVE MODE")
            with pytest.raises(psycopg.errors.LockNotAvailable):
                apply_schema_one_shot(database_url=owner_url, filename="job-status-validate.sql")
        with plane.engine.connect() as conn:
            assert conn.scalar(VERSION) == QUERY_INDEXES
            assert conn.scalars(CHECKS).all() == [False, False, False]
        apply_schema_one_shot(database_url=owner_url, filename="job-status-validate.sql")
        with plane.engine.connect() as conn:
            assert conn.scalar(VERSION) == STATUS_CHECKS
            assert conn.scalars(CHECKS).all() == [True, True, True]
        apply_schema_one_shot(database_url=owner_url, filename="job-status-reverse.sql")
        with plane.engine.connect() as conn:
            assert conn.scalar(VERSION) == QUERY_INDEXES
            assert conn.scalars(CHECKS).all() == []
