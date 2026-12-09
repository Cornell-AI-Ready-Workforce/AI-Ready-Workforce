"""The query-index one-shots match the migration, and the entry reads can use their index."""
import importlib.util
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
from time import monotonic, sleep

from alembic import command
import psycopg
import pytest
from sqlalchemy import bindparam, event, text

from app.db.session import SessionLocal
from app.services.platform_operator_reads import read_operator_participant_counts
from helpers import create_frozen_session
from rubric_backfill_fixtures import plane
from scripts.apply_schema_one_shot import apply_schema_one_shot

__all__ = ["plane"]

ONE_SHOTS = Path(__file__).resolve().parents[3] / "deploy/aws/one-shots"
PREDECESSOR = "20261113_0001_call_metrics"
FILES = {
    "ix_event_logs_session_started": "query-indexes-event-logs.sql",
    "ix_job_runs_tenant_created": "query-indexes-job-runs.sql",
    "ix_llm_call_records_tenant_created_at": "query-indexes-llm-call-records.sql",
    "ix_employee_links_tenant_batch_row": "query-indexes-employee-links.sql",
    "ix_employee_upload_batches_tenant_scenario": "query-indexes-employee-upload-batches.sql",
}


def _migration():
    path = Path(__file__).resolve().parents[1] / "alembic/versions/20261202_0001_query_indexes.py"
    spec = importlib.util.spec_from_file_location("query_indexes_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _state(conn):
    query = text("SELECT c.relname, i.indisvalid, pg_get_indexdef(i.indexrelid) FROM pg_index AS i "
                 "JOIN pg_class AS c ON c.oid = i.indexrelid WHERE c.relname IN :names ORDER BY 1")
    return conn.execute(query.bindparams(bindparam("names", expanding=True)), {"names": list(FILES)}).all()


def _version(conn):
    return conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


def test_index_files_hold_the_migration_statements():
    migration = _migration()
    assert migration.down_revision == PREDECESSOR
    for name, filename in FILES.items():
        statements = [line for line in (ONE_SHOTS / filename).read_text().splitlines() if not line.startswith("--")]
        assert statements == [migration.INDEX_SQL[name]]


def test_alembic_builds_and_drops_all_indexes(plane):
    command.upgrade(plane.cfg, "20261202_0001_query_indexes")
    with plane.engine.connect() as conn:
        assert [row[:2] for row in _state(conn)] == [(name, True) for name in sorted(FILES)]
    command.downgrade(plane.cfg, PREDECESSOR)
    with plane.engine.connect() as conn:
        assert _state(conn) == []


JOB_INDEX = "ix_job_runs_tenant_created"


def _wait_until_blocked(observer, blocker_pid):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        blocked = observer.execute(
            "SELECT 1 FROM pg_stat_activity WHERE datname = current_database() "
            "AND %s = ANY(pg_blocking_pids(pid))", (blocker_pid,)
        ).fetchone()
        if blocked:
            return
        sleep(0.02)
    pytest.fail("Index operation did not wait for the test transaction")


def _cancel_job_build(apply, plain_url, recovery_file):
    with ThreadPoolExecutor(max_workers=1) as pool, psycopg.connect(plain_url) as writer, \
            psycopg.connect(plain_url, autocommit=True) as observer:
        writer.execute("LOCK TABLE job_runs IN ROW EXCLUSIVE MODE")
        building = pool.submit(apply, FILES[JOB_INDEX])
        _wait_until_blocked(observer, writer.info.backend_pid)
        with pytest.raises(psycopg.Error, match="a build is active"):
            apply(recovery_file)
        apply("query-indexes-cancel.sql")
        with pytest.raises(psycopg.errors.QueryCanceled):
            building.result(timeout=5)
        assert observer.execute(
            "SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass(%s)", (JOB_INDEX,)
        ).fetchone() == (False,)


def _drop_while_serving(apply, plain_url, filename):
    with ThreadPoolExecutor(max_workers=1) as pool, psycopg.connect(plain_url) as reader, \
            psycopg.connect(plain_url, autocommit=True) as probe:
        reader.execute("LOCK TABLE job_runs IN ACCESS SHARE MODE")
        dropping = pool.submit(apply, filename)
        _wait_until_blocked(probe, reader.info.backend_pid)
        # A queued ACCESS EXCLUSIVE drop would block both statements behind it.
        probe.execute("SET lock_timeout = '500ms'")
        probe.execute("SELECT id FROM job_runs LIMIT 1")
        probe.execute("UPDATE job_runs SET id = id WHERE false")
        if filename == "query-indexes-reverse.sql":
            # Earlier drops already committed while the job index is waiting.
            assert probe.execute("SELECT to_regclass('public.ix_event_logs_session_started')").fetchone() == (None,)
            probe.execute("UPDATE event_logs SET id = id WHERE false")
        reader.rollback()
        dropping.result(timeout=5)


def test_one_shots_build_check_retry_and_reverse(plane):
    def apply(filename):
        apply_schema_one_shot(database_url=plane.url, filename=filename)

    command.upgrade(plane.cfg, "head")
    with plane.engine.connect() as conn:
        expected = _state(conn)
    command.downgrade(plane.cfg, PREDECESSOR)
    with pytest.raises(psycopg.Error, match="alembic_version was not 20261202_0001_query_indexes"):
        apply("query-indexes-reverse.sql")
    with pytest.raises(psycopg.Error, match="ix_event_logs_session_started is missing or INVALID"):
        apply("query-indexes.sql")
    for name, filename in FILES.items():
        if name != JOB_INDEX:
            apply(filename)

    plain_url = plane.url.replace("postgresql+psycopg://", "postgresql://", 1)
    _cancel_job_build(apply, plain_url, "query-indexes-drop-invalid.sql")
    with pytest.raises(psycopg.Error, match=f"{JOB_INDEX} is missing or INVALID"):
        apply("query-indexes.sql")
    _drop_while_serving(apply, plain_url, "query-indexes-drop-invalid.sql")
    with plane.engine.connect() as conn:
        assert _state(conn) == [row for row in expected if row[0] != JOB_INDEX]
    apply(FILES[JOB_INDEX])
    apply("query-indexes.sql")
    with plane.engine.connect() as conn:
        assert _state(conn) == expected
        assert _version(conn) == "20261202_0001_query_indexes"
    for filename in ("query-indexes.sql", "query-indexes-drop-invalid.sql"):
        with pytest.raises(psycopg.Error, match=f"alembic_version was not {PREDECESSOR}"):
            apply(filename)

    with psycopg.connect(plain_url, autocommit=True) as conn:
        conn.execute("DROP INDEX CONCURRENTLY public.ix_job_runs_tenant_created")
    _cancel_job_build(apply, plain_url, "query-indexes-reverse.sql")
    _drop_while_serving(apply, plain_url, "query-indexes-reverse.sql")
    with plane.engine.connect() as conn:
        assert _state(conn) == []
        assert _version(conn) == PREDECESSOR
    for filename in (*FILES.values(), "query-indexes.sql"):
        apply(filename)


def _generic(statement):
    # psycopg sends %(name)s placeholders; EXPLAIN (GENERIC_PLAN) plans the $n form without values.
    names = {}
    return re.sub(r"%\((\w+)\)s", lambda m: f"${names.setdefault(m[1], len(names) + 1)}", statement)


def test_operator_entry_read_sends_a_literal_event_type_that_the_partial_index_matches(client):
    statements = []
    engine = SessionLocal.kw["bind"]
    session = create_frozen_session(tenant_id="tenant_a")
    with engine.begin() as conn:
        # Make entry events sparse, independent of statistics left by earlier tests in this database.
        conn.execute(text("""
            INSERT INTO event_logs (
                id, tenant_id, session_id, event_type, payload, created_at, stream_position, occurred_at,
                schema_version, actor, producer, trust_class, producer_event_id
            )
            SELECT gen_random_uuid()::text, 'tenant_a', :session,
                CASE WHEN n = 1 THEN 'session_started' ELSE 'candidate_action' END, '{}'::json,
                now(), n, now(), '1', 'system', 'session_lifecycle', 'server_authoritative', n::text
            FROM generate_series(1, 2000) AS event_number(n)
        """), {"session": str(session.id)})
        conn.exec_driver_sql("ANALYZE event_logs")

    def record(conn, cursor, statement, parameters, context, executemany):
        if "FROM event_logs" in statement:
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        with SessionLocal() as db:
            read_operator_participant_counts(db, "tenant_a")
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert len(statements) == 1
    assert "event_logs.event_type = 'session_started'" in statements[0]
    with engine.connect() as conn:
        conn.exec_driver_sql("SET LOCAL enable_seqscan = off")
        plan = "\n".join(conn.exec_driver_sql("EXPLAIN (GENERIC_PLAN) " + _generic(statements[0])).scalars())
        conn.rollback()
    assert "ix_event_logs_session_started" in plan
