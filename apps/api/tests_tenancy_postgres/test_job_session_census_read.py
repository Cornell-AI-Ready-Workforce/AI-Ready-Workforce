"""The release runner prints aggregate census counts under forced Postgres RLS."""

from datetime import datetime, timezone
import subprocess
import sys
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy import text

from scripts.apply_schema_one_shot import apply_schema_one_shot
from tests.job_rollout_fixtures import census_database, migration_owner, seed_job
from tests.rubric_backfill_fixtures import Seed

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]

PREDECESSOR = "20261202_0001_query_indexes"
FILE = "job-session-census-read.sql"
TABLES = ("job_runs", "job_attempts", "sessions", "score_runs")
PREFIX = "schema-one-shot: NOTICE job-session-census: "


def test_census_counts_same_two_tenants_as_owner_and_superuser(postgres_admin_url, capsys):
    with census_database(postgres_admin_url, PREDECESSOR) as plane:
        a, b = uuid4().hex, uuid4().hex
        now = datetime.now(timezone.utc)
        with plane.engine.begin() as conn:
            seed = Seed(conn)
            # Only the first tenant is registered as an organization. The other has summary rows.
            seed.org(a)
            ja, jb = seed_job(conn, a, "completed", now), seed_job(conn, b, "running", now)
            conn.execute(text("UPDATE job_runs SET attempt_count = 2 WHERE id = :id"), {"id": jb})
            for tenant, job, number, status in ((a, ja, 1, "running"), (a, ja, 1, "failed"),
                                                 (a, ja, 2, "running"), (b, jb, 1, "running")):
                conn.execute(text("""
                    INSERT INTO job_attempts (id, tenant_id, job_id, attempt_no, status, started_at)
                    VALUES (:id, :tenant, :job, :number, :status, :now)
                """), dict(id=uuid4().hex, tenant=tenant, job=job, number=number, status=status, now=now))
            rubric = seed.rubric()
            for tenant, unknown in ((a, "synthetic-person@example.invalid"), (b, "secret\nother")):
                session = seed.session(tenant, seed.family(tenant, rubric), rubric)
                conn.execute(text("UPDATE sessions SET status = :unknown WHERE id = :session"),
                             dict(unknown=unknown, session=session))
                seed.score_run(tenant, session, rubric)
                conn.execute(text("""
                    UPDATE score_runs SET job_id = :job, job_attempt = 3 WHERE session_id = :session
                """), {"job": ja if tenant == a else jb, "session": session})
            # A session can exist without any tenant registry entry.
            unregistered = uuid4().hex
            seed.session(unregistered, seed.family(unregistered, rubric), rubric)
            conn.exec_driver_sql("ANALYZE job_runs, job_attempts, sessions, score_runs")
        expected = [
            "job_runs status completed 1", "job_runs status running 1", "job_runs_total 2",
            "coverage table=job_runs counted=2 estimate=2",
            "job_attempts status failed 1", "job_attempts status running 3", "job_attempts_total 4",
            "coverage table=job_attempts counted=4 estimate=4",
            "sessions status [unrecognized] 1", "sessions status [unrecognized] 1", "sessions_total 2",
            "coverage table=sessions counted=2 estimate=3",
            "score_runs status completed 2", "score_runs_total 2",
            "coverage table=score_runs counted=2 estimate=2",
            "duplicate_attempt_numbers 1", "jobs_with_multiple_running_attempts 1",
            "running_attempts_on_final_jobs 2", "jobs_with_stale_attempt_count 1",
            "jobs_with_stale_score_attempt_count_only 1",
        ]
        with migration_owner(plane, TABLES) as owner_url:
            for url in (plane.url, owner_url):
                apply_schema_one_shot(database_url=url, filename=FILE)
                assert capsys.readouterr().out.splitlines() == [PREFIX + line for line in expected]


def test_census_failure_emits_no_notice_and_no_row_context(postgres_admin_url, capsys):
    with census_database(postgres_admin_url, PREDECESSOR) as plane:
        with plane.engine.begin() as conn:
            conn.exec_driver_sql("UPDATE alembic_version SET version_num = 'unknown'")
        with pytest.raises(psycopg.errors.RaiseException) as failed:
            apply_schema_one_shot(database_url=plane.url, filename=FILE)
        assert failed.value.diag.message_primary == "job-session-census: failed SQLSTATE P0001"
        assert failed.value.diag.message_detail is None
        assert capsys.readouterr().out == ""

        cli = subprocess.run(
            [sys.executable, "-m", "scripts.apply_schema_one_shot", FILE, "--database-url", plane.url],
            capture_output=True, text=True, check=False,
        )
        assert cli.returncode == 1
        assert "schema-one-shot: NOTICE" not in cli.stdout
        assert cli.stderr.splitlines() == ["schema-one-shot: FAIL (job-session-census: failed SQLSTATE P0001)"]
