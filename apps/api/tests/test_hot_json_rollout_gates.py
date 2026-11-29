"""Hot JSON column gates: escaped-surrogate documents, unreadable documents, refused rows, and the escape plan."""
from contextlib import nullcontext
from copy import deepcopy
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.db.session import SessionLocal
from app.models.score_reports import ReportModel
from app.models.sessions import SessionModel
from app.repositories.serving_report_reads import current_serving_reports
from app.repositories.session_reads import session_index
from test_hot_json_migration import COLUMNS, downgraded, migration, reverse, run_one_shot, transactions
from test_hot_json_rollout import _before_the_roll, _score_result_id, _seed

# The literal text \ud800, then a lone low surrogate: JSON spells it "\\ud800\udc00".
ESCAPED_PAIR = '\\ud800' + '\udc00'
SECRET = 'candidate-wrote-this-secret'


def _rows(connection):
    sid = connection.scalar(text('SELECT session_id FROM reports ORDER BY session_id LIMIT 1'))
    session_row = dict(connection.execute(SessionModel.__table__.select().where(SessionModel.id == sid)).mappings().one())
    report_row = dict(connection.execute(ReportModel.__table__.select().where(ReportModel.session_id == sid)).mappings().one())
    return sid, session_row, report_row


def _insert_session(connection, session_row, snapshot):
    """A previous-image session insert: the row carries no columns."""
    new_id = str(uuid4())
    connection.execute(SessionModel.__table__.insert().values(
        {**{key: value for key, value in session_row.items() if key not in COLUMNS},
         'id': new_id, 'instrument_snapshot': snapshot}))
    return new_id


def _columns(connection, sid):
    return tuple(connection.execute(text(f"SELECT {', '.join(COLUMNS)} FROM sessions WHERE id = :id"), {'id': sid}).one())


def _gate(connection, name, index=0):
    with connection.begin_nested():
        connection.exec_driver_sql(transactions(name)[index])


def test_new_readers_serve_previous_image_writes_beside_escaped_surrogate_text(client):
    _seed()
    with SessionLocal() as db:
        connection = db.connection()
        sid, session_row, report_row = _rows(connection)
        _before_the_roll(connection)
        snapshot = {**session_row['instrument_snapshot'], 'note': ESCAPED_PAIR}
        new_id = _insert_session(connection, session_row, snapshot)
        rows = session_index(db, select(SessionModel.id).where(SessionModel.tenant_id == 'tenant_a', SessionModel.id == new_id))
        assert [(str(row.id), str(row.case.id)) for row in rows] == [(new_id, session_row['instrument_case_id'])]
        # A previous-image update of the snapshot projects the new title.
        retitled = deepcopy(snapshot)
        retitled['case']['title'] = 'Retitled case'
        connection.execute(SessionModel.__table__.update().where(SessionModel.id == new_id).values(instrument_snapshot=retitled))
        assert _columns(connection, new_id)[1] == 'Retitled case'
        # A previous-image report insert, then a payload update, beside the same text.
        connection.execute(ReportModel.__table__.delete().where(ReportModel.session_id == sid))
        payload = {**report_row['payload'], 'note': ESCAPED_PAIR}
        connection.execute(ReportModel.__table__.insert().values(
            {**{key: value for key, value in report_row.items() if key != 'score_result_id'}, 'payload': payload}))
        summaries = current_serving_reports(lambda: nullcontext(db), [sid], tenant_id='tenant_a')
        assert summaries[sid]['score_result']['id'] == report_row['score_result_id']
        rescored = deepcopy(payload)
        rescored['score_result']['id'] = str(uuid4())
        connection.execute(ReportModel.__table__.update().where(ReportModel.session_id == sid).values(payload=rescored))
        assert _score_result_id(connection, sid) == rescored['score_result']['id']
        db.rollback()


def test_unreadable_documents_null_their_columns_and_the_gates_name_only_their_ids(client):
    _seed()
    with SessionLocal() as db:
        connection = db.connection()
        sid, session_row, report_row = _rows(connection)
        _before_the_roll(connection)
        # No document is unreadable once escaped, so an identity escape stands in for one.
        connection.exec_driver_sql('CREATE OR REPLACE FUNCTION public.hot_json_escape(raw text, alternate boolean) '
                                   'RETURNS text LANGUAGE sql IMMUTABLE AS $fn$ SELECT raw $fn$')
        unreadable = {**session_row['instrument_snapshot'], 'note': SECRET + '\x00'}
        # A writer's values do not survive a document that the SQL cannot read.
        connection.execute(SessionModel.__table__.update().where(SessionModel.id == sid).values(instrument_snapshot=unreadable))
        assert _columns(connection, sid) == (None, None, None)
        connection.execute(ReportModel.__table__.update().where(ReportModel.session_id == sid).values(
            payload={**report_row['payload'], 'note': SECRET + '\x00'}))
        assert _score_result_id(connection, sid) is None
        with pytest.raises(Exception):
            session_index(db, select(SessionModel.id).where(SessionModel.tenant_id == 'tenant_a', SessionModel.id == sid))
        # The first backfill transaction fixes what it can read and commits; the gates then name the rows.
        _gate(connection, 'hot-json-columns-backfill.sql')
        for name, index in (('hot-json-columns-backfill.sql', 1), ('hot-json-columns-not-null.sql', 0)):
            with pytest.raises(DBAPIError) as raised:
                _gate(connection, name, index)
            message = str(raised.value)
            assert '1 sessions and 1 reports cannot be read as JSON' in message and sid in message, message
            assert SECRET not in message and 'JSON data' not in message, message
        db.rollback()


def test_the_pre_roll_backfill_gate_refuses_rows_that_the_runtime_refuses(client):
    _seed()
    with SessionLocal() as db:
        connection = db.connection()
        sid, session_row, report_row = _rows(connection)
        _before_the_roll(connection)
        snapshot = deepcopy(session_row['instrument_snapshot'])
        snapshot['case']['tenant_id'] = 'tenant_b'
        refused = _insert_session(connection, session_row, snapshot)
        connection.execute(ReportModel.__table__.update().where(ReportModel.session_id == sid).values(
            payload={**report_row['payload'], 'score_result': {**report_row['payload']['score_result'], 'id': ''}}))
        _gate(connection, 'hot-json-columns-backfill.sql')
        with pytest.raises(DBAPIError) as raised:
            _gate(connection, 'hot-json-columns-backfill.sql', 1)
        message = str(raised.value.orig)
        assert 'the runtime refuses 1 sessions and 1 reports' in message and refused in message and sid in message, message
        db.rollback()


# STABLE, not VOLATILE: PostgreSQL keeps a subquery whose target list calls a volatile function.
_PROBE = """ALTER FUNCTION public.hot_json_escape(text, boolean) RENAME TO hot_json_escape_counted;
CREATE FUNCTION public.hot_json_escape(raw text, alternate boolean) RETURNS text LANGUAGE plpgsql STABLE AS $fn$
BEGIN
    PERFORM set_config('hot_json.escapes', CAST(CAST(COALESCE(NULLIF(current_setting('hot_json.escapes', true), ''), '0')
        AS integer) + 1 AS text), true);
    RETURN public.hot_json_escape_counted(raw, alternate);
END $fn$;
"""


@pytest.mark.parametrize('call', ["(SELECT case_id FROM public.hot_json_session_case(CAST(:doc AS json), 'tenant_a'))",
                                  'public.hot_json_report_result_id(CAST(:doc AS json))'])
def test_each_spelling_of_the_escape_runs_once_per_call(client, call):
    revision = migration()
    with SessionLocal() as db:
        connection = db.connection()
        downgraded(connection, revision)
        connection.exec_driver_sql(revision.COLUMN_SQL + revision.SYNC_SQL + _PROBE)
        # A NUL escape makes both spellings run: the escape, then its alternate.
        connection.execute(text(f'SELECT {call}'), {'doc': '{"case": {}, "score_result": {"id": "x"}, "note": "\\u0000"}'})
        assert connection.scalar(text("SELECT current_setting('hot_json.escapes')")) == '2'
        db.rollback()


def test_the_validate_reverse_runs_while_the_sync_triggers_exist(client):
    _seed()
    with SessionLocal() as db:
        connection = db.connection()
        _before_the_roll(connection)
        run_one_shot(connection, 'hot-json-columns-not-null.sql')
        connection.exec_driver_sql(reverse('hot-json-columns-validate.sql'))
        assert connection.scalar(text("SELECT count(*) FROM pg_constraint WHERE conname LIKE '%instrument_case_id_not_null'")) == 0
        assert connection.scalar(text("SELECT count(*) FROM pg_trigger WHERE tgname LIKE 'hot_json_%'")) == 2
        db.rollback()
