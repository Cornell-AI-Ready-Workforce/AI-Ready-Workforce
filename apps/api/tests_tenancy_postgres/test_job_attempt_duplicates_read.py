"""Count duplicate attempt numbers through the release runner under forced RLS."""

from datetime import datetime, timedelta, timezone
import subprocess
import sys
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy import text

from scripts.apply_schema_one_shot import apply_schema_one_shot
from tests.job_rollout_fixtures import census_database, migration_owner, seed_job
from tests.rubric_backfill_fixtures import Seed, digests

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]

FILE = "job-attempt-duplicates-read.sql"
PREFIX = "schema-one-shot: NOTICE job-attempt-duplicates: "
TABLES = ("job_runs", "job_attempts", "sessions", "score_runs")
QUERY_INDEXES = "20261202_0001_query_indexes"
STATUS_CHECKS = "20261209_0001_job_status_checks"
START = datetime(2026, 1, 31, 23, 59, 59, tzinfo=timezone.utc)


def _attempt(conn, tenant, job, number, status, seconds=0, *, code=None, detail=None):
    conn.execute(text("""
        INSERT INTO job_attempts (id, tenant_id, job_id, attempt_no, status, started_at, error_code, error_detail)
        VALUES (:id, :tenant, :job, :number, :status, :started, :code, :detail)
    """), dict(id=uuid4().hex, tenant=tenant, job=job, number=number, status=status,
               started=START + timedelta(seconds=seconds), code=code, detail=detail))


def _check_counts(url, capsys, expected):
    apply_schema_one_shot(database_url=url, filename=FILE)
    assert capsys.readouterr().out.splitlines() == [PREFIX + line for line in sorted(expected)]


def test_duplicate_counts_under_forced_rls_and_as_superuser(postgres_admin_url, capsys):
    with census_database(postgres_admin_url, QUERY_INDEXES) as plane:
        with plane.engine.begin() as conn:
            seed = Seed(conn)
            a, b = seed.org(uuid4().hex), uuid4().hex
            rubric = seed.rubric()
            shared = seed.session(a, seed.family(a, rubric), rubric)
            family = seed.family(b, rubric)
            other = seed.session(b, family, rubric)
            # A score run target can share a value with an unrelated session.
            unrelated = seed.session(b, family, rubric)
            conn.execute(text("UPDATE sessions SET status = 'private' WHERE id = :id"), {"id": other})
            score = seed_job(conn, a, "completed", START)
            export = seed_job(conn, a, "completed", START)
            generate = seed_job(conn, b, "running", START)
            unknown = seed_job(conn, b, "private", START)
            for job, kind, target, session, counter in (
                (score, "score", "session", shared, 3), (export, "export", "session", shared, 0),
                (generate, "private_feedback", "score_run", unrelated, 5), (unknown, "private", "session", other, 1),
            ):
                conn.execute(text("""
                    UPDATE job_runs SET job_type = :kind, target_type = :target, target_id = :session,
                                        attempt_count = :counter WHERE id = :job
                """), dict(kind=kind, target=target, session=session, counter=counter, job=job))
            _attempt(conn, a, score, 1, "completed")
            _attempt(conn, a, score, 1, "completed", 0.5)
            _attempt(conn, a, score, 3, "failed")
            _attempt(conn, a, score, 3, "completed", 1)
            _attempt(conn, a, score, 8, "running")
            _attempt(conn, a, export, 2, "interrupted", 2)
            _attempt(conn, a, export, 2, "completed", 3)
            _attempt(conn, a, export, 2, "completed", 62)
            for seconds in (2, 3, 4, 3602):
                _attempt(conn, b, generate, 4, "failed", seconds, detail="private" if seconds == 4 else None)
            _attempt(conn, b, unknown, 0, "private")
            _attempt(conn, b, unknown, 0, "private", code="private")
            # A different tenant's reference must not link the export to a score run.
            for tenant, session, job, number in ((a, shared, score, 1), (b, other, export, 2)):
                seed.score_run(tenant, session, rubric)
                conn.execute(text("UPDATE score_runs SET job_id = :job, job_attempt = :n WHERE session_id = :s"),
                             dict(job=job, n=number, s=session))

        expected = [
            "duplicate_groups 5", "rows_in_groups 13", "jobs_affected 4", "tenants_affected 2",
            "sessions_affected 2", "exact_copies 1",
            "job_type score 2", "job_type export 1", "job_type private_feedback 1", "job_type [unrecognized] 1",
            "job_status completed 3", "job_status running 1", "job_status [unrecognized] 1",
            "group_size 2 3", "group_size 3 1", "group_size 4+ 1",
            "attempt_no 1 1", "attempt_no 2 1", "attempt_no 3+ 2", "attempt_no [unrecognized] 1",
            "attempt_statuses completed+completed 1", "attempt_statuses completed+failed 1",
            "attempt_statuses completed+completed+interrupted 1", "attempt_statuses failed+failed+failed+failed 1",
            "attempt_statuses [unrecognized]+[unrecognized] 1",
            "first_month 2026-01 3", "first_month 2026-02 2",
            "gap under_1s 2", "gap 1s_to_under_1m 1", "gap 1m_to_under_1h 1", "gap 1h+ 1",
            "matching_score_run 1", "job_has_score_run 2",
            "session_status completed 1", "session_status [unrecognized] 1",
            "attempt_count above 2", "attempt_count equal 0", "attempt_count below 2",
        ]
        before = digests(plane)
        with migration_owner(plane, TABLES) as url:
            for connection in (url, plane.url):
                _check_counts(connection, capsys, expected)
        assert digests(plane) == before


def test_no_duplicates(postgres_admin_url, capsys):
    with census_database(postgres_admin_url, STATUS_CHECKS) as plane:
        with plane.engine.begin() as conn:
            tenant = uuid4().hex
            job = seed_job(conn, tenant, "completed", START)
            _attempt(conn, tenant, job, 1, "running")
        with migration_owner(plane, TABLES) as url:
            _check_counts(url, capsys, [
                "duplicate_groups 0", "rows_in_groups 0", "jobs_affected 0", "tenants_affected 0",
                "sessions_affected 0", "exact_copies 0", "matching_score_run 0",
                "job_has_score_run 0",
                "attempt_count above 0", "attempt_count equal 0", "attempt_count below 0",
            ])


def test_duplicate_groups_match_census(postgres_admin_url, capsys):
    with census_database(postgres_admin_url, STATUS_CHECKS) as plane:
        with plane.engine.begin() as conn:
            tenant = uuid4().hex
            for counter, numbers in ((1, (1, 1, 1)), (3, (1, 1, 3, 3, 8))):
                job = seed_job(conn, tenant, "completed", START)
                conn.execute(text("UPDATE job_runs SET attempt_count = :n WHERE id = :job"), dict(n=counter, job=job))
                for number in numbers:
                    _attempt(conn, tenant, job, number, "completed")
        with migration_owner(plane, TABLES) as url:
            apply_schema_one_shot(database_url=url, filename="job-session-census-read.sql")
            census = capsys.readouterr().out.splitlines()
            apply_schema_one_shot(database_url=url, filename=FILE)
            counts = capsys.readouterr().out.splitlines()
        census_total, = [int(line.split()[-1]) for line in census if " duplicate_attempt_numbers " in line]
        duplicate_groups, = [int(line.split()[-1]) for line in counts if line.startswith(PREFIX + "duplicate_groups ")]
        assert duplicate_groups == census_total == 3
        assert PREFIX + "attempt_count equal 1" in counts
        assert PREFIX + "attempt_count below 1" in counts


def test_duplicate_reader_rejects_later_revision_without_row_context(postgres_admin_url, capsys):
    with census_database(postgres_admin_url, "20261209_0002_job_attempt_rules") as plane:
        with pytest.raises(psycopg.errors.RaiseException) as failed:
            apply_schema_one_shot(database_url=plane.url, filename=FILE)
        assert failed.value.diag.message_primary == "job-attempt-duplicates: failed SQLSTATE P0001"
        assert failed.value.diag.message_detail is None
        assert capsys.readouterr().out == ""
        cli = subprocess.run(
            [sys.executable, "-m", "scripts.apply_schema_one_shot", FILE, "--database-url", plane.url],
            capture_output=True, text=True, check=False,
        )
        assert cli.returncode == 1
        assert cli.stdout == ""
        assert cli.stderr.splitlines() == ["schema-one-shot: FAIL (job-attempt-duplicates: failed SQLSTATE P0001)"]
