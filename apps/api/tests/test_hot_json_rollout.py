"""Mixed-image rollout gates for the hot JSON columns: sync triggers, reconciling backfill, concurrent index."""
import json
import os
import threading
import time
from contextlib import nullcontext
from copy import deepcopy
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.db.session import SessionLocal
from app.models.score_reports import ReportModel
from app.models.sessions import SessionModel
from app.repositories.serving_report_reads import current_serving_reports
from app.repositories.session_reads import session_index
from scripts.apply_schema_one_shot import apply_schema_one_shot
from test_hot_json_migration import COLUMNS, downgraded, migration, run_one_shot, transactions


def _seed():
    from app.core.principal_context import PrincipalContext, with_principal
    from test_staff_read_queries import seed_staff_run

    with with_principal(PrincipalContext('tenant_a', 'staff', 'staff', ('admin',))):
        seed_staff_run(1)


def _before_the_roll(connection):
    downgraded(connection, migration())
    for name in ('hot-json-columns.sql', 'hot-json-columns-index.sql', 'hot-json-columns-backfill.sql'):
        run_one_shot(connection, name)


def _score_result_id(connection, sid):
    return connection.scalar(text('SELECT score_result_id FROM reports WHERE session_id = :id'), {'id': sid})


def test_new_readers_serve_rows_that_the_previous_image_writes_during_the_roll(client):
    _seed()
    with SessionLocal() as db:
        connection = db.connection()
        sid = connection.scalar(text('SELECT session_id FROM reports ORDER BY session_id LIMIT 1'))
        session_row = dict(connection.execute(SessionModel.__table__.select().where(SessionModel.id == sid)).mappings().one())
        report_row = dict(connection.execute(ReportModel.__table__.select().where(ReportModel.session_id == sid)).mappings().one())
        _before_the_roll(connection)
        # The previous image inserts sessions and reports without the columns.
        new_id = str(uuid4())
        connection.execute(SessionModel.__table__.insert().values(
            {**{key: value for key, value in session_row.items() if key not in COLUMNS}, 'id': new_id}))
        connection.execute(ReportModel.__table__.delete().where(ReportModel.session_id == sid))
        connection.execute(ReportModel.__table__.insert().values(
            {key: value for key, value in report_row.items() if key != 'score_result_id'}))
        rows = session_index(db, select(SessionModel.id).where(SessionModel.tenant_id == 'tenant_a', SessionModel.id == new_id))
        assert [(str(row.id), str(row.case.id), row.case.title) for row in rows] == [
            (new_id, session_row['instrument_case_id'], session_row['instrument_case_title'])]
        summaries = current_serving_reports(lambda: nullcontext(db), [sid], tenant_id='tenant_a')
        assert summaries[sid]['score_result']['id'] == report_row['score_result_id']
        db.rollback()


def test_backfill_reconciles_a_report_that_the_previous_image_replaced(client):
    _seed()
    with SessionLocal() as db:
        connection = db.connection()
        sid = connection.scalar(text('SELECT session_id FROM reports ORDER BY session_id LIMIT 1'))
        payload = json.loads(connection.scalar(text('SELECT payload::text FROM reports WHERE session_id = :id'), {'id': sid}))
        _before_the_roll(connection)
        assert _score_result_id(connection, sid) == payload['score_result']['id']

        def replace(result_id):
            # The previous image's rescore replaces the payload and leaves the column alone.
            rescored = deepcopy(payload)
            rescored['score_result']['id'] = result_id
            connection.execute(text('UPDATE reports SET payload = cast(:payload AS json) WHERE session_id = :id'),
                               {'payload': json.dumps(rescored), 'id': sid})

        rescored_id = str(uuid4())
        replace(rescored_id)
        assert _score_result_id(connection, sid) == rescored_id
        # A replacement the trigger did not see stays stale until the next backfill.
        connection.exec_driver_sql('ALTER TABLE reports DISABLE TRIGGER hot_json_reports_sync')
        missed_id = str(uuid4())
        replace(missed_id)
        assert _score_result_id(connection, sid) == rescored_id
        connection.exec_driver_sql('ALTER TABLE reports ENABLE TRIGGER hot_json_reports_sync')
        for body in transactions('hot-json-columns-backfill.sql'):
            connection.exec_driver_sql(body)
        assert _score_result_id(connection, sid) == missed_id
        db.rollback()


def _index_state(connection):
    return connection.execute('SELECT indisvalid, pg_get_indexdef(indexrelid) FROM pg_index WHERE indexrelid = to_regclass(%s)',
                              ('public.' + migration().INDEX,)).fetchone()


def test_index_one_shot_builds_while_reads_and_writes_continue():
    database_url = os.environ['AIW_DATABASE_URL']
    plain = database_url.replace('postgresql+psycopg://', 'postgresql://', 1)
    index = 'public.' + migration().INDEX
    errors = []
    build = threading.Thread(target=lambda: errors.extend(_attempt(database_url)))
    with psycopg.connect(plain, autocommit=True) as admin, psycopg.connect(plain) as writer, \
            psycopg.connect(plain) as client:
        before = _index_state(admin)
        assert before is not None and before[0]
        try:
            apply_schema_one_shot(database_url=database_url, filename='hot-json-columns-index-drop.sql')
            assert _index_state(admin) is None
            # An open write transaction makes the build wait, as a live request would.
            writer.execute('UPDATE sessions SET tenant_id = tenant_id WHERE false')
            build.start()
            for _ in range(100):
                waiting = admin.execute("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
                                        "AND datname = current_database() AND query LIKE '%CREATE INDEX CONCURRENTLY%' "
                                        "AND pid <> pg_backend_pid()").fetchone()[0]
                if waiting:
                    break
                time.sleep(0.05)
            assert waiting == 1
            # While the build waits, another connection reads and writes sessions without waiting.
            client.execute("SET lock_timeout = '1s'")
            client.execute('SELECT count(*) FROM sessions').fetchone()
            client.execute('UPDATE sessions SET tenant_id = tenant_id WHERE false')
            client.rollback()
            writer.rollback()
            build.join(timeout=30)
            assert not build.is_alive() and errors == []
            assert _index_state(admin) == before
            with pytest.raises(psycopg.errors.DuplicateTable):
                apply_schema_one_shot(database_url=database_url, filename='hot-json-columns-index.sql')
        finally:
            writer.rollback()
            if build.ident is not None:
                build.join(timeout=30)
            state = _index_state(admin)
            if state is None or not state[0]:
                admin.execute(f'DROP INDEX IF EXISTS {index}')
                admin.execute(before[1])


def _attempt(database_url):
    try:
        apply_schema_one_shot(database_url=database_url, filename='hot-json-columns-index.sql')
    except Exception as exc:  # The thread reports any failure to the test.
        return [exc]
    return []


def test_backfill_and_not_null_refuse_an_invalid_index(client):
    with SessionLocal() as db:
        connection = db.connection()
        connection.execute(text('UPDATE pg_index SET indisvalid = false WHERE indexrelid = to_regclass(:name)'),
                           {'name': 'public.' + migration().INDEX})
        for name in ('hot-json-columns-backfill.sql', 'hot-json-columns-not-null.sql'):
            with pytest.raises(DBAPIError, match='ix_sessions_tenant_instrument_case is missing or INVALID; run '
                                                 'hot-json-columns-index-drop.sql, then hot-json-columns-index.sql'):
                with connection.begin_nested():
                    connection.exec_driver_sql(transactions(name)[0])
        db.rollback()
