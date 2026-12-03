"""The query-index one-shots match the migration, and the entry reads can use their index."""
import importlib.util
import os
from pathlib import Path
import re

from alembic import command
import psycopg
import pytest
from sqlalchemy import bindparam, event, text

from app.db.session import SessionLocal
from app.services.platform_operator_reads import read_operator_participant_counts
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


def _apply(filename):
    apply_schema_one_shot(database_url=os.environ["AIW_DATABASE_URL"], filename=filename)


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


def test_one_shots_build_check_retry_and_reverse(client):
    engine = SessionLocal.kw["bind"]
    with engine.begin() as conn:
        expected = _state(conn)
        assert [row[:2] for row in expected] == [(name, True) for name in sorted(FILES)]
        original = _version(conn)
        for name in FILES:
            conn.execute(text(f"DROP INDEX {name}"))
        conn.execute(text("UPDATE alembic_version SET version_num = :v"), {"v": PREDECESSOR})
    try:
        with pytest.raises(psycopg.Error, match="ix_event_logs_session_started is missing or INVALID"):
            _apply("query-indexes.sql")
        for filename in FILES.values():
            _apply(filename)
        with engine.begin() as conn:
            conn.execute(text("UPDATE pg_index SET indisvalid = false "
                              "WHERE indexrelid = to_regclass('public.ix_job_runs_tenant_created')"))
        with pytest.raises(psycopg.Error, match="ix_job_runs_tenant_created is missing or INVALID"):
            _apply("query-indexes.sql")
        _apply("query-indexes-drop-invalid.sql")
        with engine.connect() as conn:
            assert [row[0] for row in _state(conn)] == sorted(FILES.keys() - {"ix_job_runs_tenant_created"})
        _apply("query-indexes-job-runs.sql")
        _apply("query-indexes.sql")
        with engine.connect() as conn:
            assert _state(conn) == expected
            assert _version(conn) == "20261202_0001_query_indexes"
        with pytest.raises(psycopg.Error, match=f"alembic_version was not {PREDECESSOR}"):
            _apply("query-indexes.sql")
        with pytest.raises(psycopg.Error, match=f"alembic_version was not {PREDECESSOR}"):
            _apply("query-indexes-drop-invalid.sql")
        reverse = (ONE_SHOTS / "query-indexes.sql").read_text().split("-- Reverse", 1)[1].splitlines()[1:]
        with engine.connect() as conn:
            conn.exec_driver_sql("\n".join(line.removeprefix("-- ") for line in reverse))
            conn.commit()
            assert _state(conn) == []
            assert _version(conn) == PREDECESSOR
        for filename in (*FILES.values(), "query-indexes.sql"):
            _apply(filename)
    finally:
        with engine.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num = :v"), {"v": original})


def _generic(statement):
    # psycopg sends %(name)s placeholders; EXPLAIN (GENERIC_PLAN) plans the $n form without values.
    names = {}
    return re.sub(r"%\((\w+)\)s", lambda m: f"${names.setdefault(m[1], len(names) + 1)}", statement)


def test_operator_entry_read_sends_a_literal_event_type_that_the_partial_index_matches(client):
    statements = []
    engine = SessionLocal.kw["bind"]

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
