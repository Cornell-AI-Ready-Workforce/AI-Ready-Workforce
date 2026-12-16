"""Run the proposed repair against disposable databases with forced tenant policies."""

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
FILE = "job-attempt-duplicates-repair.sql"
PREFIX = "schema-one-shot: NOTICE job-attempt-duplicates-repair: "
TABLES = ("job_runs", "job_attempts", "sessions", "score_runs")
QUERY = "20261202_0001_query_indexes"
CHECKS = "20261209_0001_job_status_checks"
START = datetime(2026, 9, 1, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)


def _attempt(conn, tenant, job, number, start, status="failed", *, code=None, end=60):
    key = uuid4().hex
    conn.execute(text("""
        INSERT INTO job_attempts (id, tenant_id, job_id, attempt_no, status, started_at, completed_at, error_code)
        VALUES (:key, :tenant, :job, :number, :status, :start, :finish, :code)
    """), dict(key=key, tenant=tenant, job=job, number=number, status=status, start=start,
               finish=None if end is None else start + timedelta(seconds=end), code=code))
    return key


def _run(seed, tenant, job, number, created, session=None):
    rubric = seed.rubric()
    session = session or seed.session(tenant, seed.family(tenant, rubric), rubric)
    seed.conn.execute(text("""
        INSERT INTO score_runs (id, tenant_id, session_id, scorer_version, rubric_record_id,
            rubric_version, created_at, job_id, job_attempt, status, is_current)
        VALUES (:key, :tenant, :session, 's1', :rubric, '1.0', :created, :job, :number, 'failed', false)
    """), dict(key=uuid4().hex, tenant=tenant, session=session, rubric=rubric, created=created, job=job, number=number))


def _repair(url, capsys, *, groups=0, rows=0, jobs=0):
    apply_schema_one_shot(database_url=url, filename=FILE)
    assert capsys.readouterr().out.splitlines() == [PREFIX + line for line in (
        f"groups_repaired {groups}", f"rows_renumbered {rows}", f"jobs_touched {jobs}",
        f"counters_raised {jobs}", "groups_left 0", "ambiguous_groups 0",
    )]


def _refusal(url, message):
    cli = subprocess.run(
        [sys.executable, "-m", "scripts.apply_schema_one_shot", FILE, "--database-url", url],
        capture_output=True, text=True, check=False,
    )
    assert cli.returncode == 1
    assert cli.stdout == ""
    assert cli.stderr.splitlines() == [f"schema-one-shot: FAIL (job-attempt-duplicates-repair: failed SQLSTATE {message})"]


def test_finished_jobs_keep_run_links_and_pass_the_number_build(postgres_admin_url, capsys):
    with census_database(postgres_admin_url, CHECKS) as plane:
        expected, counters = {}, {}
        with plane.engine.begin() as conn:
            seed = Seed(conn)
            tenant = seed.org(uuid4().hex)
            rubric = seed.rubric()
            family = seed.family(tenant, rubric)
            group = 0
            for i, highest in enumerate([3] * 7 + [2] * 2 + [1] * 4):
                session = seed.session(tenant, family, rubric)
                conn.execute(text("UPDATE sessions SET status = :s WHERE id = :id"),
                             dict(s="scored" if i < 10 else "void", id=session))
                job = seed_job(conn, tenant, "completed", START)
                conn.execute(text("""
                    UPDATE job_runs SET job_type = :kind, target_type = 'session', target_id = :session,
                        attempt_count = :n WHERE id = :job
                """), dict(kind="score" if i < 11 else "annotate_segments", session=session, n=highest, job=job))
                moved = []
                for number in range(1, highest + 1):
                    group += 1
                    start = START.replace(month=9 if group <= 6 else 10) + number * HOUR
                    statuses = {1: ("failed", "failed", "failed"), 2: ("completed", "failed"),
                                3: ("failed", "interrupted")}.get(group, ("failed", "failed"))
                    keeper = 1 if group in (1, 2) else 0
                    if i < 11:
                        _run(seed, tenant, job, number, start + keeper * 6 * HOUR + timedelta(seconds=10), session)
                    for k, status in enumerate(statuses):
                        when = start + k * 6 * HOUR
                        key = _attempt(conn, tenant, job, number, when, status, code=None if group == 4 else str(k))
                        if k == keeper:
                            expected[key] = number
                        else:
                            moved.append((when, key))
                for offset, (_, key) in enumerate(sorted(moved), 1):
                    expected[key] = highest + offset
                counters[job] = highest + len(moved)

        def unchanged_columns():
            with plane.engine.connect() as conn:
                return conn.exec_driver_sql("""
                    SELECT
                        (SELECT md5(string_agg((to_jsonb(a) - 'attempt_no')::text, '|' ORDER BY id)) FROM job_attempts a),
                        (SELECT md5(string_agg((to_jsonb(j) - 'attempt_count')::text, '|' ORDER BY id)) FROM job_runs j)
                """).one()

        before = digests(plane)
        original = unchanged_columns()
        with migration_owner(plane, TABLES) as url:
            apply_schema_one_shot(database_url=url, filename="job-attempt-duplicates-read.sql")
            lines = capsys.readouterr().out.splitlines()
            for metric in ("duplicate_groups 29", "rows_in_groups 59", "matching_score_run 27",
                           "exact_copies 1", "attempt_statuses failed+failed 26", "gap 1h+ 29"):
                assert "schema-one-shot: NOTICE job-attempt-duplicates: " + metric in lines
            _repair(url, capsys, groups=29, rows=30, jobs=13)
            with plane.engine.connect() as conn:
                actual = dict(conn.exec_driver_sql("SELECT id, attempt_no FROM job_attempts").all())
                raised = dict(conn.exec_driver_sql("SELECT id, attempt_count FROM job_runs").all())
                assert len(actual) == 59 and all(actual.get(key) == n for key, n in expected.items())
                assert len(raised) == 13 and all(raised.get(key) == n for key, n in counters.items())
            after = digests(plane)
            assert {table for table in before if before[table] != after[table]} == {"job_attempts", "job_runs"}
            assert unchanged_columns() == original
            _repair(url, capsys)
            assert digests(plane) == after
            for filename, metric in (("job-session-census-read.sql", "duplicate_attempt_numbers"),
                                     ("job-attempt-duplicates-read.sql", "duplicate_groups")):
                apply_schema_one_shot(database_url=url, filename=filename)
                assert any(line.endswith(f" {metric} 0") for line in capsys.readouterr().out.splitlines())
            apply_schema_one_shot(database_url=url, filename="job-attempt-index-number.sql")
            with plane.engine.connect() as conn:
                assert conn.scalar(text("""
                    SELECT indisvalid AND indisunique FROM pg_index
                    WHERE indexrelid = 'uq_job_attempts_tenant_job_number'::regclass
                """))


def test_tenant_scope_and_number_floor_include_singletons_counters_and_score_runs(postgres_admin_url, capsys):
    with census_database(postgres_admin_url, QUERY) as plane:
        with plane.engine.begin() as conn:
            seed = Seed(conn)
            a, b = seed.org(uuid4().hex), uuid4().hex
            seed.public_profile(b)
            for tenant, counter, score in ((a, 1, 9), (b, 11, 3), (b, 1, 3)):
                job = seed_job(conn, tenant, "completed", START)
                conn.execute(text("UPDATE job_runs SET attempt_count = :n WHERE id = :job"), dict(n=counter, job=job))
                _attempt(conn, tenant, job, 1, START + HOUR)
                _attempt(conn, tenant, job, 1, START)
                _attempt(conn, tenant, job, 7, START + 2 * HOUR)
                _run(seed, tenant, job, score, START)
                # A foreign run must neither select the later keeper nor raise this job's floor.
                _run(seed, b if tenant == a else a, job, 1, START + HOUR)
                _run(seed, b if tenant == a else a, job, 50, START)
            conn.exec_driver_sql("DELETE FROM job_dispatch_summary")
        with migration_owner(plane, TABLES) as url:
            _repair(url, capsys, groups=3, rows=3, jobs=3)
        with plane.engine.connect() as conn:
            assert conn.exec_driver_sql("""
                SELECT attempt_count, array_agg(attempt_no ORDER BY a.started_at)
                FROM job_attempts a JOIN job_runs j ON j.id = a.job_id AND j.tenant_id = a.tenant_id
                GROUP BY j.id ORDER BY attempt_count
            """).all() == [(8, [1, 8, 7]), (10, [1, 10, 7]), (12, [1, 12, 7])]


def test_unregistered_tenant_duplicates_stay_untouched(postgres_admin_url, capsys):
    with census_database(postgres_admin_url, QUERY) as plane:
        with plane.engine.begin() as conn:
            tenant = uuid4().hex
            job = seed_job(conn, tenant, "completed", START)
            _attempt(conn, tenant, job, 1, START)
            _attempt(conn, tenant, job, 1, START + HOUR)
            conn.execute(text("DELETE FROM job_dispatch_summary WHERE tenant_id = :tenant"), dict(tenant=tenant))
        before = digests(plane)
        with migration_owner(plane, TABLES) as url:
            _repair(url, capsys)
        assert digests(plane) == before


def test_score_run_at_either_endpoint_keeps_the_later_attempt(postgres_admin_url, capsys):
    with census_database(postgres_admin_url, CHECKS) as plane:
        with plane.engine.begin() as conn:
            seed = Seed(conn)
            tenant = seed.org(uuid4().hex)
            job = seed_job(conn, tenant, "completed", START)
            for number, seconds in ((1, 0), (2, 60)):
                start = START + 2 * number * HOUR
                _attempt(conn, tenant, job, number, start - HOUR)
                _attempt(conn, tenant, job, number, start, end=60)
                _run(seed, tenant, job, number, start + timedelta(seconds=seconds))
        with migration_owner(plane, TABLES) as url:
            _repair(url, capsys, groups=2, rows=2, jobs=1)
        with plane.engine.connect() as conn:
            assert conn.scalars(text("SELECT attempt_no FROM job_attempts ORDER BY started_at")).all() == [3, 1, 4, 2]


def test_permanently_failed_job_blocks_repair_of_completed_job(postgres_admin_url):
    with census_database(postgres_admin_url, CHECKS) as plane:
        with plane.engine.begin() as conn:
            tenant = Seed(conn).org(uuid4().hex)
            for status in ("completed", "failed_permanent"):
                job = seed_job(conn, tenant, status, START)
                _attempt(conn, tenant, job, 1, START)
                _attempt(conn, tenant, job, 1, START + HOUR)
        before = digests(plane)
        with migration_owner(plane, TABLES) as url:
            _refusal(url, "JAD01 ineligible_groups 1 ambiguous_groups 0 groups_left 2")
        assert digests(plane) == before


def test_ineligible_and_ambiguous_groups_refuse_the_whole_batch(postgres_admin_url):
    with census_database(postgres_admin_url, QUERY) as plane:
        with plane.engine.begin() as conn:
            seed = Seed(conn)
            a, b = seed.org(uuid4().hex), seed.org(uuid4().hex)
            for status in ("pending", "running", "retrying", "completed"):
                job = seed_job(conn, a, status, START)
                for n in (1, 2):
                    _attempt(conn, a, job, n, START)
                    _attempt(conn, a, job, n, START + HOUR)
                if status == "completed":
                    _attempt(conn, a, job, 3, START, "running", end=None)
            job = seed_job(conn, b, "completed", START)
            # No match, two matches, a missing end, and a reversed interval.
            for n, (offset, end) in enumerate(((3600, 60), (0, 60), (0, None), (0, -1)), 1):
                _attempt(conn, b, job, n, START, end=end)
                _attempt(conn, b, job, n, START + timedelta(seconds=offset))
                _run(seed, b, job, n, START + timedelta(seconds=120 if n == 1 else 1))
            valid = seed_job(conn, b, "completed", START)
            _attempt(conn, b, valid, 1, START)
            _attempt(conn, b, valid, 1, START + HOUR)
        before = digests(plane)
        with migration_owner(plane, TABLES) as url:
            _refusal(url, "JAD01 ineligible_groups 8 ambiguous_groups 4 groups_left 13")
        assert digests(plane) == before


def test_rejects_unapproved_revision_and_multiple_heads(postgres_admin_url):
    with census_database(postgres_admin_url, "20261209_0002_job_attempt_rules") as plane:
        _refusal(plane.url, "P0001")
        with plane.engine.begin() as conn:
            conn.exec_driver_sql("DELETE FROM alembic_version")
            conn.execute(text("INSERT INTO alembic_version VALUES (:v)"), [{"v": QUERY}, {"v": CHECKS}])
        _refusal(plane.url, "P0001")


def test_repair_waits_for_job_lock_and_rolls_back_on_write_failure(postgres_admin_url, capsys):
    with census_database(postgres_admin_url, QUERY) as plane:
        with plane.engine.begin() as conn:
            tenant = uuid4().hex
            job = seed_job(conn, tenant, "completed", START)
            _attempt(conn, tenant, job, 1, START)
            _attempt(conn, tenant, job, 1, START + HOUR)
        before = digests(plane)
        with migration_owner(plane, TABLES) as url:
            with plane.engine.begin() as holder:
                holder.exec_driver_sql("SELECT id FROM job_runs FOR UPDATE")
                with pytest.raises(psycopg.errors.LockNotAvailable) as failed:
                    apply_schema_one_shot(database_url=url, filename=FILE)
                assert failed.value.diag.message_primary == "job-attempt-duplicates-repair: failed SQLSTATE 55P03"
                assert capsys.readouterr().out == ""
            with plane.engine.begin() as conn:
                conn.exec_driver_sql("""
                    CREATE FUNCTION refuse_counter() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN RAISE EXCEPTION 'private'; END $$;
                    CREATE TRIGGER refuse_counter BEFORE UPDATE ON job_runs
                    FOR EACH ROW EXECUTE FUNCTION refuse_counter()
                """)
            _refusal(url, "P0001")
        assert digests(plane) == before
