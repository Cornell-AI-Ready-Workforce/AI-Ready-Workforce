"""The live attempt stages refuse stale counters and recover failed concurrent builds."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import subprocess
import sys
from time import monotonic, sleep
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.services.job_claim import claim_job
from job_rollout_fixtures import migration_owner, seed_job
from rubric_backfill_fixtures import Seed, plane
from scripts.apply_schema_one_shot import apply_schema_one_shot

__all__ = ["plane"]

STATUS_CHECKS = "20261209_0001_job_status_checks"
ATTEMPT_RULES = "20261209_0002_job_attempt_rules"
HEAD = "20261209_0003_dispatch_summary"
NUMBER = "job-attempt-index-number.sql"
RUNNING = "job-attempt-index-running.sql"
FINALIZE = "job-attempt-rules.sql"
STALE = "job-attempt-rules: stale attempt counters 1; run job-attempt-counter-repair.sql"
VERSION = text("SELECT version_num FROM alembic_version")
INDEXES = text("""
    SELECT indexrelid::regclass::text, indisvalid FROM pg_index
    WHERE indexrelid IN (to_regclass('uq_job_attempts_tenant_job_number'), to_regclass('uq_job_attempts_one_running'))
    ORDER BY 1
""")


def _seed_attempts(plane, *, count=0, numbers=(1, 2), status="completed"):
    now = datetime.now(timezone.utc)
    tenant = uuid4().hex
    with plane.engine.begin() as conn:
        job = seed_job(conn, tenant, "pending", now)
        conn.execute(text("UPDATE job_runs SET attempt_count = :count WHERE id = :job"), dict(count=count, job=job))
        for number in numbers:
            conn.execute(text("""
                INSERT INTO job_attempts (id, tenant_id, job_id, attempt_no, status, started_at)
                VALUES (:id, :tenant, :job, :number, :status, :now)
            """), dict(id=uuid4().hex, tenant=tenant, job=job, number=number, status=status, now=now))
    return job


def _apply(url, filename):
    apply_schema_one_shot(database_url=url, filename=filename)


def test_attempt_rollout_blocks_stale_counter_then_real_claim_works_at_head(plane, capsys):
    command.upgrade(plane.cfg, STATUS_CHECKS)
    job = _seed_attempts(plane)
    with pytest.raises(DBAPIError) as alembic:
        command.upgrade(plane.cfg, ATTEMPT_RULES)
    assert alembic.value.orig.diag.message_primary == STALE

    owner_tables = ("job_runs", "job_attempts", "job_dispatch_summary")
    with migration_owner(plane, owner_tables, owns_dispatch_function=True) as url:
        _apply(url, "job-session-census-read.sql")
        lines = capsys.readouterr().out.splitlines()
        assert "schema-one-shot: NOTICE job-session-census: jobs_with_stale_attempt_count 1" in lines
        for name in (NUMBER, RUNNING, FINALIZE):
            with pytest.raises(psycopg.Error) as rejected:
                _apply(url, name)
            assert rejected.value.diag.message_primary == STALE
        with plane.engine.connect() as conn:
            assert conn.scalar(VERSION) == STATUS_CHECKS
            assert conn.execute(INDEXES).all() == []

        _apply(url, "job-attempt-counter-repair.sql")
        assert capsys.readouterr().out.splitlines() == [
            "schema-one-shot: NOTICE job-attempt-counter-repair: repaired 1; stale running 0"
        ]
        with plane.engine.connect() as conn:
            assert conn.execute(text("""
                SELECT attempt_count, max_attempts FROM job_runs WHERE id = :job
            """), {"job": job}).one() == (2, 5)
        _apply(url, "job-attempt-counter-repair.sql")
        assert capsys.readouterr().out.splitlines() == [
            "schema-one-shot: NOTICE job-attempt-counter-repair: repaired 0; stale running 0"
        ]
        for name in (NUMBER, RUNNING, FINALIZE, "job-dispatch-summary-lock.sql"):
            _apply(url, name)

    now = datetime.now(timezone.utc)
    with Session(plane.engine) as db:
        result = claim_job(db, worker_id="test", now=now, lease_expires_at=now + timedelta(minutes=5),
                           supported_job_types=frozenset({"generate"}), interactive_only=False)
        assert result is not None and result[0].id == job
        assert db.scalar(VERSION) == HEAD
        assert db.execute(text("""
            SELECT attempt_no, status FROM job_attempts WHERE job_id = :job ORDER BY attempt_no
        """), {"job": job}).all() == [(1, "completed"), (2, "completed"), (3, "running")]


def test_counter_repair_includes_score_attempts_and_skips_running_jobs(plane, capsys):
    command.upgrade(plane.cfg, STATUS_CHECKS)
    running = _seed_attempts(plane)
    pending = _seed_attempts(plane, numbers=())
    with plane.engine.begin() as conn:
        conn.execute(text("UPDATE job_runs SET status='running' WHERE id=:job"), {"job": running})
        tenant = conn.scalar(text("SELECT tenant_id FROM job_runs WHERE id = :job"), {"job": pending})
        seed = Seed(conn)
        rubric = seed.rubric()
        session = seed.session(tenant, seed.family(tenant, rubric), rubric)
        seed.score_run(tenant, session, rubric)
        conn.execute(text("""
            UPDATE score_runs SET job_id = :job, job_attempt = 4 WHERE session_id = :session
        """), {"job": pending, "session": session})

    repair = "job-attempt-counter-repair.sql"
    census = "job-session-census-read.sql"
    with migration_owner(plane, ("job_runs", "job_attempts")) as owner_url:
        _apply(owner_url, census)
        lines = capsys.readouterr().out.splitlines()
        assert "schema-one-shot: NOTICE job-session-census: jobs_with_stale_attempt_count 1" in lines
        assert "schema-one-shot: NOTICE job-session-census: jobs_with_stale_score_attempt_count_only 1" in lines
        _apply(owner_url, repair)
        assert capsys.readouterr().out.splitlines() == [
            "schema-one-shot: NOTICE job-attempt-counter-repair: repaired 1; stale running 1",
        ]
        _apply(owner_url, repair)
        assert capsys.readouterr().out.splitlines() == [
            "schema-one-shot: NOTICE job-attempt-counter-repair: repaired 0; stale running 1",
        ]
        _apply(owner_url, census)
        lines = capsys.readouterr().out.splitlines()
        assert "schema-one-shot: NOTICE job-session-census: jobs_with_stale_attempt_count 1" in lines
        assert "schema-one-shot: NOTICE job-session-census: jobs_with_stale_score_attempt_count_only 0" in lines
    with plane.engine.connect() as conn:
        assert conn.execute(text("""
            SELECT status, attempt_count, max_attempts FROM job_runs WHERE id IN (:pending, :running) ORDER BY status
        """), {"pending": pending, "running": running}).all() == [("pending", 4, 7), ("running", 0, 3)]


def test_attempt_build_failure_drops_only_invalid_index_and_can_reverse(plane):
    command.upgrade(plane.cfg, STATUS_CHECKS)
    job = _seed_attempts(plane, count=1, numbers=(1, 1))
    _apply(plane.url, RUNNING)
    with pytest.raises(psycopg.errors.UniqueViolation):
        _apply(plane.url, NUMBER)
    with plane.engine.connect() as conn:
        assert conn.execute(INDEXES).all() == [
            ("uq_job_attempts_one_running", True), ("uq_job_attempts_tenant_job_number", False),
        ]
    with pytest.raises(psycopg.errors.RaiseException, match="missing or INVALID"):
        _apply(plane.url, FINALIZE)
    _apply(plane.url, "job-attempt-index-drop-invalid.sql")
    with plane.engine.begin() as conn:
        assert conn.execute(INDEXES).all() == [("uq_job_attempts_one_running", True)]
        assert conn.scalar(VERSION) == STATUS_CHECKS
        conn.execute(text("DELETE FROM job_attempts WHERE id = (SELECT min(id) FROM job_attempts WHERE job_id = :job)"),
                     {"job": job})
    _apply(plane.url, NUMBER)
    _apply(plane.url, FINALIZE)
    _apply(plane.url, "job-attempt-rules-reverse.sql")
    with plane.engine.connect() as conn:
        assert conn.scalar(VERSION) == STATUS_CHECKS
        assert conn.execute(INDEXES).all() == []


def test_attempt_build_cli_keeps_primary_errors_without_duplicate_key_values(plane):
    command.upgrade(plane.cfg, STATUS_CHECKS)
    job = _seed_attempts(plane, count=0, numbers=(1, 1), status="running")
    with plane.engine.connect() as conn:
        tenant = conn.scalar(text("SELECT tenant_id FROM job_runs WHERE id = :job"), {"job": job})

    def failed_build(name):
        cli = subprocess.run(
            [sys.executable, "-m", "scripts.apply_schema_one_shot", name, "--database-url", plane.url],
            capture_output=True, text=True, check=False,
        )
        assert cli.returncode == 1
        assert tenant not in cli.stdout + cli.stderr and job not in cli.stdout + cli.stderr, name
        return cli.stderr.splitlines()

    builds = (
        (NUMBER, "uq_job_attempts_tenant_job_number"),
        (RUNNING, "uq_job_attempts_one_running"),
    )
    for name, index in builds:
        assert failed_build(name) == [
            f"schema-one-shot: FAIL (file={name} failed SQLSTATE JAR01 index={index}: {STALE})",
        ]

    with plane.engine.begin() as conn:
        conn.execute(text("UPDATE job_runs SET attempt_count = 1 WHERE id = :job"), {"job": job})
    for name, index in builds:
        assert failed_build(name) == [
            f'schema-one-shot: FAIL (file={name} failed SQLSTATE 23505 index={index}: '
            f'could not create unique index "{index}")',
        ]


def test_cancel_stops_only_the_live_attempt_build(plane, capsys):
    command.upgrade(plane.cfg, STATUS_CHECKS)
    with ThreadPoolExecutor(max_workers=1) as tasks, plane.engine.begin() as holder:
        holder.exec_driver_sql("LOCK TABLE job_attempts IN SHARE UPDATE EXCLUSIVE MODE")
        build = tasks.submit(_apply, plane.url, NUMBER)
        deadline = monotonic() + 3
        with plane.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as probe:
            while not probe.scalar(text("""
                SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE datname = current_database()
                    AND wait_event_type = 'Lock' AND query LIKE '%CREATE UNIQUE INDEX CONCURRENTLY uq_job_attempts_tenant_job_number%'
                    AND pid <> pg_backend_pid())
            """)):
                assert not build.done() and monotonic() < deadline, "attempt index build did not reach the lock wait"
                sleep(0.02)
        _apply(plane.url, "job-attempt-index-cancel.sql")
        with pytest.raises(psycopg.errors.QueryCanceled):
            build.result(timeout=5)
        assert capsys.readouterr().out.splitlines() == ["schema-one-shot: NOTICE job-attempt-index-cancel: canceled 1"]
