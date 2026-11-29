"""Hot JSON one-shots through the real runner: notices, transaction boundaries, the escape check, and the cancel file."""
import os
import re
import threading
import time

import psycopg
import pytest
from sqlalchemy import text

from app.db.session import SessionLocal
from app.models.score_reports import ReportModel
from app.models.sessions import SessionModel
from scripts.apply_schema_one_shot import apply_schema_one_shot
from test_hot_json_migration import migration, transactions
from test_hot_json_rollout import _before_the_roll, _index_state, _seed

UNRELATED = 'ix_hot_json_unrelated_probe'


def _urls():
    database_url = os.environ['AIW_DATABASE_URL']
    return database_url, database_url.replace('postgresql+psycopg://', 'postgresql://', 1)


def test_the_runner_commits_each_transaction_of_a_file_and_prints_its_notices(tmp_path, capsys):
    database_url, plain = _urls()
    (tmp_path / 'probe.sql').write_text(
        'BEGIN; CREATE TABLE hot_json_runner_probe (n integer); INSERT INTO hot_json_runner_probe VALUES (1);\n'
        "DO $$ BEGIN RAISE NOTICE 'probe: % rows', (SELECT count(*) FROM hot_json_runner_probe); END $$; COMMIT;\n"
        'BEGIN; INSERT INTO hot_json_runner_probe VALUES (2); SELECT 1 / 0; COMMIT;\n', encoding='utf-8')
    try:
        with pytest.raises(psycopg.errors.DivisionByZero):
            apply_schema_one_shot(database_url=database_url, filename='probe.sql', one_shots_dir=tmp_path)
        assert 'schema-one-shot: NOTICE probe: 1 rows\n' in capsys.readouterr().out
        with psycopg.connect(plain) as connection:
            assert connection.execute('SELECT array_agg(n) FROM hot_json_runner_probe').fetchone()[0] == [1]
    finally:
        with psycopg.connect(plain, autocommit=True) as connection:
            connection.execute('DROP TABLE IF EXISTS hot_json_runner_probe')


def _escape_counts(connection, notices):
    connection.exec_driver_sql(transactions('hot-json-columns-escape-check.sql')[0])
    found = re.fullmatch(r'hot-json-columns: (\d+) sessions and (\d+) reports hold a \\u0000 or lone surrogate escape',
                         notices[-1])
    return int(found[1]), int(found[2])


def test_the_escape_check_counts_only_real_nul_and_lone_surrogate_escapes(client):
    _seed()
    with SessionLocal() as db:
        connection = db.connection()
        notices = []
        connection.connection.driver_connection.add_notice_handler(lambda diagnostic: notices.append(diagnostic.message_primary))
        sid = connection.scalar(text('SELECT session_id FROM reports ORDER BY session_id LIMIT 1'))
        snapshot = connection.scalar(text('SELECT instrument_snapshot FROM sessions WHERE id = :id'), {'id': sid})
        payload = connection.scalar(text('SELECT payload FROM reports WHERE session_id = :id'), {'id': sid})
        _before_the_roll(connection)
        sessions, reports = _escape_counts(connection, notices)

        def write(note, report_note):
            connection.execute(SessionModel.__table__.update().where(SessionModel.id == sid).values(
                instrument_snapshot={**snapshot, 'note': note}))
            connection.execute(ReportModel.__table__.update().where(ReportModel.session_id == sid).values(
                payload={**payload, 'note': report_note}))
            return _escape_counts(connection, notices)

        # The literal text \u0000 and a paired surrogate are readable as they are.
        assert write('\\u0000', '𐀀') == (sessions, reports)
        # A NUL, and a lone low surrogate after the literal text \ud800.
        assert write('\x00', '\\ud800' + '\udc00') == (sessions + 1, reports + 1)
        db.rollback()


def _waiting_builds(admin):
    return admin.execute("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
                         "AND datname = current_database() AND query LIKE '%CREATE INDEX CONCURRENTLY%' "
                         "AND pid <> pg_backend_pid()").fetchone()[0]


def _run(target, errors):
    def body():
        try:
            target()
        except Exception as exc:  # The thread reports any failure to the test.
            errors.append(exc)
    thread = threading.Thread(target=body)
    thread.start()
    return thread


def test_the_cancel_file_stops_only_the_waiting_case_index_build(capsys):
    database_url, plain = _urls()
    index = 'public.' + migration().INDEX
    ours, theirs, threads = [], [], []
    with psycopg.connect(plain, autocommit=True) as admin, psycopg.connect(plain) as writer, \
            psycopg.connect(plain, autocommit=True) as unrelated:
        before = _index_state(admin)
        assert before is not None and before[0]
        try:
            apply_schema_one_shot(database_url=database_url, filename='hot-json-columns-index-drop.sql')
            # An open write transaction on both tables makes both builds wait.
            writer.execute('UPDATE sessions SET tenant_id = tenant_id WHERE false')
            writer.execute('UPDATE reports SET tenant_id = tenant_id WHERE false')
            threads.append(_run(lambda: apply_schema_one_shot(
                database_url=database_url, filename='hot-json-columns-index.sql'), ours))
            threads.append(_run(lambda: unrelated.execute(
                f'CREATE INDEX CONCURRENTLY {UNRELATED} ON reports (tenant_id)'), theirs))
            for _ in range(100):
                if _waiting_builds(admin) == 2:
                    break
                time.sleep(0.05)
            assert _waiting_builds(admin) == 2
            capsys.readouterr()
            apply_schema_one_shot(database_url=database_url, filename='hot-json-columns-index-cancel.sql')
            assert (f'schema-one-shot: NOTICE hot-json-columns: canceled 1 build(s) of {migration().INDEX}\n'
                    in capsys.readouterr().out)
            threads[0].join(timeout=30)
            assert len(ours) == 1 and isinstance(ours[0], psycopg.errors.QueryCanceled), ours
            # The unrelated build still waits, then finishes once the writer ends.
            assert threads[1].is_alive() and _waiting_builds(admin) == 1
            writer.rollback()
            threads[1].join(timeout=30)
            assert not threads[1].is_alive() and theirs == []
            # An idle backend whose last query held the statement is not a build.
            unrelated.execute(f'SELECT 1 -- {migration().INDEX_SQL.strip()}')
            with pytest.raises(psycopg.errors.RaiseException, match=f'no build of {migration().INDEX} was running'):
                apply_schema_one_shot(database_url=database_url, filename='hot-json-columns-index-cancel.sql')
            # The drop-and-rerun retry restores the index.
            apply_schema_one_shot(database_url=database_url, filename='hot-json-columns-index-drop.sql')
            apply_schema_one_shot(database_url=database_url, filename='hot-json-columns-index.sql')
            assert _index_state(admin) == before
        finally:
            writer.rollback()
            for thread in threads:
                thread.join(timeout=30)
            admin.execute(f'DROP INDEX IF EXISTS public.{UNRELATED}')
            state = _index_state(admin)
            if state is None or not state[0]:
                admin.execute(f'DROP INDEX IF EXISTS {index}')
                admin.execute(before[1])
