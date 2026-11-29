"""The sync triggers and the backfill SQL derive the runtime's case and report columns, or refuse the row."""
from copy import deepcopy
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.session import SessionLocal
from app.models.score_reports import ReportModel
from app.models.sessions import SessionModel
from app.schemas.instrument_integrity import InstrumentSnapshotError, validated_snapshot_case
from test_hot_json_migration import COLUMNS, downgraded, migration


def _case_variants(case):
    upper, simple = case['id'].upper(), case['id'].replace('-', '')

    def edit(**changes):
        value = deepcopy(case)
        for key, change in changes.items():
            if change is KeyError:
                value.pop(key, None)
            else:
                value[key] = change
        return value

    # (label, snapshot change): each runs through validated_snapshot_case and the backfill SQL.
    return [
        ('valid', {}), ('uuid_upper', {'case': edit(id=upper)}), ('uuid_simple', {'case': edit(id=simple)}),
        ('uuid_braced', {'case': edit(id='{' + case['id'] + '}')}), ('uuid_urn', {'case': edit(id='urn:uuid:' + case['id'])}),
        ('uuid_urn_upper', {'case': edit(id='URN:UUID:' + case['id'])}), ('uuid_space', {'case': edit(id=' ' + case['id'])}),
        ('uuid_braced_simple', {'case': edit(id='{' + simple + '}')}), ('uuid_newline', {'case': edit(id=case['id'] + '\n')}),
        ('uuid_number', {'case': edit(id=12345)}), ('uuid_null', {'case': edit(id=None)}), ('uuid_missing', {'case': edit(id=KeyError)}),
        ('title_255', {'case': edit(title='é' * 255)}), ('title_256', {'case': edit(title='x' * 256)}),
        ('title_number', {'case': edit(title=7)}), ('title_nul', {'case': edit(title='Case\x00')}),
        ('title_literal_escape', {'case': edit(title='Case \\u0000')}), ('scenario_missing', {'case': edit(scenario=KeyError)}),
        ('scenario_number', {'case': edit(scenario=3)}), ('format_default', {'case': edit(assessment_format=KeyError)}),
        ('format_case_study', {'case': edit(assessment_format='case_study')}), ('format_null', {'case': edit(assessment_format=None)}),
        ('format_unknown', {'case': edit(assessment_format='essay')}), ('tenant_other', {'case': edit(tenant_id='tenant_b')}),
        ('tenant_alias_only', {'case': edit(tenant_id=KeyError, organization_id=case['tenant_id'])}),
        ('tenant_alias_same', {'case': edit(organization_id=case['tenant_id'])}),
        ('tenant_alias_other', {'case': edit(organization_id='tenant_b')}), ('tenant_alias_null', {'case': edit(organization_id=None)}),
        ('envelope_missing', {'pack': KeyError}), ('case_list', {'case': []}), ('case_missing', {'case': KeyError}),
        ('unrelated_nul', {'note': 'a\x00b'}), ('unrelated_high_surrogate', {'note': '\ud800'}),
        ('unrelated_low_surrogate', {'note': 'x\udc00'}), ('title_surrogate', {'case': edit(title='Case \ud800')}),
        ('title_emoji', {'case': edit(title='Case \U0001f600')}), ('title_backslash', {'case': edit(title='C:\\cases\\')}),
        ('title_literal_escape_beside_nul', {'note': 'a\x00b', 'case': edit(title='Case \\u0000')}),
        ('title_literal_surrogate_beside_nul', {'note': 'a\x00b', 'case': edit(title='Case \\ud800')}),
        ('tenant_nul', {'case': edit(tenant_id=case['tenant_id'] + '\x00')}), ('snapshot_empty', None),
    ]


def _runtime(snapshot, tenant):
    try:
        case = validated_snapshot_case(snapshot, tenant_id=tenant)
    except InstrumentSnapshotError:
        return (None, None, None)
    try:
        # psycopg cannot encode a lone surrogate, so the runtime cannot store such a title.
        case.title.encode()
    except UnicodeEncodeError:
        return (None, None, None)
    return (str(case.id), case.title, case.assessment_format)


@pytest.mark.parametrize('mode', ['backfill', 'trigger'])
def test_sync_sql_derives_the_runtime_columns_or_refuses(client, mode):
    from helpers import create_frozen_session

    revision = migration()
    template = create_frozen_session(tenant_id='tenant_a')
    with SessionLocal() as db:
        connection = db.connection()
        base = dict(connection.execute(SessionModel.__table__.select().where(SessionModel.id == str(template.id))).mappings().one())
        downgraded(connection, revision)
        connection.exec_driver_sql(revision.COLUMN_SQL + revision.SYNC_SQL + revision.INDEX_SQL.replace(' CONCURRENTLY', ''))
        if mode == 'backfill':
            # Rows written before step 1, or by a write that the trigger did not see.
            connection.exec_driver_sql('ALTER TABLE sessions DISABLE TRIGGER hot_json_sessions_sync; '
                                       'ALTER TABLE reports DISABLE TRIGGER hot_json_reports_sync')
        expected, sessions, reports = {}, [], []
        for label, change in _case_variants(base['instrument_snapshot']['case']):
            snapshot = {} if change is None else {**base['instrument_snapshot'], **change}
            for key, value in (change or {}).items():
                if value is KeyError:
                    snapshot.pop(key)
            sid = str(uuid4())
            sessions.append({**base, 'id': sid, 'instrument_snapshot': snapshot, **dict.fromkeys(COLUMNS)})
            expected[sid] = (label, _runtime(snapshot, 'tenant_a'))
        # Reports: the ReportModel listener accepts a non-empty string id; the column holds 36 characters.
        for embedded, result in (({'id': 'r' * 36}, 'r' * 36), ({'id': 'r' * 37}, None), ({'id': ''}, None), ({'id': None}, None),
                                 ({'id': 5}, None), ({}, None), (None, None), ({'id': 'nul', 'note': 'a\x00b'}, 'nul'),
                                 ({'id': 'sur', 'note': '\udc00'}, 'sur'), ({'id': 'a\x00b'}, None), ({'id': '\ud800'}, None)):
            reports.append(({'session_id': sessions[len(reports)]['id'], 'tenant_id': 'tenant_a',
                             'payload': {'score_result': embedded}}, result))
        connection.execute(SessionModel.__table__.insert(), sessions)
        connection.execute(ReportModel.__table__.insert(), [{**row, 'score_result_id': None} for row, _ in reports])
        assert {'valid', 'uuid_upper', 'title_255', 'unrelated_nul', 'unrelated_high_surrogate', 'title_emoji',
                'title_literal_escape_beside_nul', 'tenant_alias_same'} <= {
            label for label, values in expected.values() if values[0] is not None}
        assert {'title_surrogate', 'tenant_nul', 'title_nul'} <= {label for label, values in expected.values() if values[0] is None}

        def assert_columns():
            stored = {row[0]: (row[1:]) for row in connection.execute(text(
                f"SELECT id, {', '.join(COLUMNS)} FROM sessions WHERE id = ANY(:ids)"), {'ids': list(expected)})}
            assert {expected[sid][0]: tuple(stored[sid]) for sid in expected} == {label: values for label, values in expected.values()}
            for row, result in reports:
                assert connection.scalar(text('SELECT score_result_id FROM reports WHERE session_id = :id'),
                                         {'id': row['session_id']}) == result

        if mode == 'trigger':
            assert_columns()
        else:
            connection.exec_driver_sql('ALTER TABLE sessions ENABLE TRIGGER hot_json_sessions_sync; '
                                       'ALTER TABLE reports ENABLE TRIGGER hot_json_reports_sync')
        # The template session predates step 1 in both modes.
        connection.execute(text("SELECT set_config('aiw.hot_json_batch', '0', true)"))
        connection.exec_driver_sql(revision.BACKFILL_SQL)
        assert_columns()
        refused = sum(values[0] is None for _, values in expected.values())
        with pytest.raises(DBAPIError, match=f'hot-json-columns: the runtime refuses {refused} sessions and 8 reports, and 0 '
                                             'sessions and 0 reports cannot be read as JSON; repair these rows'):
            connection.exec_driver_sql(revision.NOT_NULL_SQL)
        db.rollback()
