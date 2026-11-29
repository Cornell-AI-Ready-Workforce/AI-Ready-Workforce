"""PostgreSQL backfill, forced-RLS, runtime parity, and isolated-plane gates for the hot JSON columns."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db.session import SessionLocal
from app.models.sessions import SessionModel
from app.schemas.cases import AssessmentFormat
from app.schemas.instrument_integrity import InstrumentSnapshotError, require_instrument_snapshot
from app.services.org_directory import ensure_organization

ROOT = Path(__file__).resolve().parents[3]
PREDECESSOR = '20261102_0001_revision_format'
COLUMNS = ('instrument_case_id', 'instrument_case_title', 'instrument_assessment_format')
ONE_SHOTS = ('hot-json-columns.sql', 'hot-json-columns-index.sql', 'hot-json-columns-backfill.sql',
             'hot-json-columns-not-null.sql', 'hot-json-columns-validate.sql')

from tests.recovery_day_sql_scope import one_shot_test_path


def migration():
    path = ROOT / 'apps/api/alembic/versions/20261104_0001_hot_json_columns.py'
    spec = importlib.util.spec_from_file_location('hot_json_migration', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def one_shot(name):
    return one_shot_test_path(name).read_text()


def transactions(name):
    """The forward SQL of a one-shot, one string per transaction that it commits."""
    sql = one_shot(name).split('-- Reverse', 1)[0]
    if 'BEGIN;\n' not in sql:
        # The index one-shot runs outside a transaction; test_hot_json_rollout runs the real file.
        return [sql.replace(' CONCURRENTLY', '')]
    return [part.split('COMMIT;', 1)[0] for part in sql.split('BEGIN;\n')[1:]]


def run_one_shot(connection, name):
    for body in transactions(name):
        connection.exec_driver_sql(body)


def reverse(name):
    return '\n'.join(line.removeprefix('-- ') for line in one_shot(name).split('-- Reverse', 1)[1].splitlines()[1:]
                     if line not in {'-- BEGIN;', '-- COMMIT;'})


def upgrade(connection, revision, *, tenant=None):
    config = Config()
    config.attributes['migration_tenant_id'] = tenant
    with Operations.context(MigrationContext.configure(connection, environment_context=SimpleNamespace(config=config))):
        revision.upgrade()


def as_owner(connection, owner, *, isolated=False):
    """Run as a table owner under forced RLS, as the production migrations task does."""
    if isolated:
        # An isolated data plane has tenant rows without a local organization registry.
        connection.execute(text('CREATE TEMP TABLE organizations (id text PRIMARY KEY)'))
    connection.execute(text(f'CREATE ROLE {owner} NOSUPERUSER NOBYPASSRLS'))
    connection.execute(text(f'GRANT USAGE, CREATE ON SCHEMA public TO {owner}'))
    for table in ('sessions', 'score_results', 'reports'):
        connection.execute(text(f'ALTER TABLE {table} OWNER TO {owner}'))
    connection.execute(text(f'GRANT SELECT ON organizations TO {owner}'))
    connection.execute(text(f'GRANT SELECT, UPDATE ON alembic_version TO {owner}'))
    connection.execute(text("SELECT set_config('app.current_tenant_id', '', true)"))
    connection.execute(text(f'SET LOCAL ROLE {owner}'))
    assert connection.scalar(text('SELECT count(*) FROM sessions')) == 0


def downgraded(connection, revision):
    with Operations.context(MigrationContext.configure(connection)):
        revision.downgrade()
    connection.execute(text('UPDATE alembic_version SET version_num = :version'), {'version': PREDECESSOR})


def test_migration_sql_matches_the_one_shots_and_runtime_sets():
    revision = migration()
    assert revision.down_revision == PREDECESSOR
    step_1, index, backfill, not_null, validate = (transactions(name) for name in ONE_SHOTS)
    assert [revision.COLUMN_SQL in step_1[0], revision.SYNC_SQL in step_1[0]] == [True, True]
    assert index == [one_shot('hot-json-columns-index.sql').replace(' CONCURRENTLY', '')]
    assert revision.INDEX_SQL in one_shot('hot-json-columns-index.sql')
    assert one_shot('hot-json-columns-index-drop.sql').endswith(f'\nDROP INDEX CONCURRENTLY IF EXISTS public.{revision.INDEX};\n')
    assert [revision.INDEX_GUARD_SQL + revision.BACKFILL_SQL in backfill[0], revision.REMAINING_SQL in backfill[1]] == [True, True]
    assert revision.NOT_NULL_SQL in not_null[0] and revision.INDEX_GUARD_SQL in revision.NOT_NULL_SQL
    assert [revision.VALIDATE_SQL in validate[0], revision.DROP_SYNC_SQL in validate[1]] == [True, True]
    assert set(revision.ASSESSMENT_FORMATS) == set(AssessmentFormat.__args__)
    envelope = dict.fromkeys(revision.SNAPSHOT_KEYS)
    assert require_instrument_snapshot(envelope) is envelope
    for key in revision.SNAPSHOT_KEYS:
        with pytest.raises(InstrumentSnapshotError, match=f'malformed:{key}$'):
            require_instrument_snapshot({k: v for k, v in envelope.items() if k != key})


@pytest.mark.parametrize('deployment,isolated', [('alembic', False), ('alembic', True), ('one_shot', False)])
def test_hot_json_backfill_under_forced_rls_then_validates_and_downgrades(client, deployment, isolated):
    from app.core.principal_context import PrincipalContext, with_principal
    from test_staff_read_queries import seed_staff_run

    expected = {}
    for tenant in (('tenant_a',) if isolated else ('tenant_a', 'tenant_b')):
        ensure_organization(tenant)
        with with_principal(PrincipalContext(tenant, 'staff', 'staff', ('admin',))):
            template, _ = seed_staff_run(3, tenant_id=tenant)
            expected[tenant] = template.instrument_snapshot['case']
    revision = migration()
    owner = 'hot_json_' + uuid4().hex
    with SessionLocal() as db:
        connection = db.connection()
        expected_index = connection.scalar(text("SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_sessions_tenant_instrument_case'"))
        downgraded(connection, revision)
        # A NUL escape anywhere in either document must not stop the backfill (#420).
        documents = {}
        for table, key, column in (('sessions', 'id', 'instrument_snapshot'), ('reports', 'session_id', 'payload')):
            for row_id, raw in connection.execute(text(f'SELECT {key}, {column}::text FROM {table}')).all():
                document = json.loads(raw)
                document['unrelated'] = 'literal \\u0000 and NUL \x00'
                documents[table, row_id] = json.dumps(document)
                connection.execute(text(f'UPDATE {table} SET {column} = cast(:document AS json) WHERE {key} = :id'),
                                   {'document': documents[table, row_id], 'id': row_id})
        as_owner(connection, owner, isolated=isolated)
        if deployment == 'alembic':
            upgrade(connection, revision, tenant='tenant_a' if isolated else None)
        else:
            with pytest.raises(DBAPIError, match=f'alembic_version was not {PREDECESSOR}'), connection.begin_nested():
                connection.execute(text("UPDATE alembic_version SET version_num = 'wrong'"))
                run_one_shot(connection, 'hot-json-columns.sql')
            run_one_shot(connection, 'hot-json-columns.sql')
            run_one_shot(connection, 'hot-json-columns-index.sql')
            # Small batches prove each run resumes where the last stopped: 8 sessions (with the templates), 6 reports.
            connection.execute(text("SELECT set_config('aiw.hot_json_batch', '4', true)"))
            fill, remaining = transactions('hot-json-columns-backfill.sql')
            runs = 0
            while True:
                connection.exec_driver_sql(fill)
                runs += 1
                try:
                    with connection.begin_nested():
                        connection.exec_driver_sql(remaining)
                    break
                except DBAPIError as exc:
                    assert 'still differ from their JSON; run hot-json-columns-backfill.sql again' in str(exc) and runs < 6
            assert runs == 4
            for name in ONE_SHOTS[3:]:
                run_one_shot(connection, name)
            assert connection.scalar(text('SELECT version_num FROM alembic_version')) == revision.revision
        assert connection.scalar(text("SELECT current_setting('app.current_tenant_id')")) == ''
        assert connection.scalar(text("SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_sessions_tenant_instrument_case'")) == expected_index
        assert set(connection.execute(text("""SELECT conname, convalidated FROM pg_constraint
            WHERE contype = 'n' AND conname = ANY(:names)"""), {'names': [f'{table}_{column}_not_null' for table, column in revision.NOT_NULL]}).all()) == {
            (f'{table}_{column}_not_null', True) for table, column in revision.NOT_NULL}
        assert connection.scalar(text('SELECT count(*) FROM sessions')) == 0
        for tenant, case in expected.items():
            connection.execute(text("SELECT set_config('app.current_tenant_id', :tenant, true)"), {'tenant': tenant})
            rows = connection.execute(text(f"SELECT {', '.join(COLUMNS)} FROM sessions")).all()
            assert len(rows) == 4 and set(rows) == {(case['id'], case['title'], case['assessment_format'])}
            assert connection.scalar(text('SELECT count(*) FROM reports r JOIN score_results s '
                                          'ON s.tenant_id = r.tenant_id AND s.id = r.score_result_id')) == 3
            for column in COLUMNS:
                with pytest.raises(IntegrityError), connection.begin_nested():
                    connection.execute(text(f'UPDATE sessions SET {column} = NULL'))
        connection.execute(text('RESET ROLE'))
        for (table, row_id), encoded in documents.items():
            key, column = ('id', 'instrument_snapshot') if table == 'sessions' else ('session_id', 'payload')
            assert connection.scalar(text(f'SELECT {column}::text FROM {table} WHERE {key} = :id'), {'id': row_id}) == encoded
        connection.execute(text(f'SET LOCAL ROLE {owner}'))
        if deployment == 'alembic':
            with Operations.context(MigrationContext.configure(connection)):
                revision.downgrade()
        else:
            connection.exec_driver_sql(reverse('hot-json-columns-validate.sql'))
            connection.exec_driver_sql(reverse('hot-json-columns.sql'))
            assert connection.scalar(text('SELECT version_num FROM alembic_version')) == PREDECESSOR
        connection.execute(text('RESET ROLE'))
        assert connection.scalar(text("SELECT count(*) FROM information_schema.columns WHERE table_name = 'reports' "
                                      "AND column_name = 'score_result_id'")) == 0
        assert list(connection.scalars(text("SELECT relforcerowsecurity FROM pg_class WHERE relname IN ('sessions', 'reports')"))) == [True, True]
        db.rollback()


@pytest.mark.parametrize('corruption', [
    None, 'legacy_protocol_omitted', 'overall_score', 'scored_at', 'needs_human_review', 'trigger_codes',
    'dimension_scores', 'scoring_protocol', 'missing_result', 'other_session',
])
def test_not_null_refuses_reports_that_differ_from_their_score_result(client, corruption):
    from app.core.principal_context import PrincipalContext, with_principal
    from test_staff_read_queries import seed_staff_run

    with with_principal(PrincipalContext('tenant_a', 'staff', 'staff', ('admin',))):
        seed_staff_run(2)
    revision = migration()
    with SessionLocal() as db:
        connection = db.connection()
        sid, other = connection.scalars(text('SELECT session_id FROM reports ORDER BY session_id')).all()
        payload = connection.scalar(text('SELECT payload::text FROM reports WHERE session_id = :id'), {'id': sid})
        score = json.loads(payload)['score_result']
        assert score['scoring_protocol'] == 'steps_v1'
        downgraded(connection, revision)
        connection.exec_driver_sql(revision.COLUMN_SQL + revision.SYNC_SQL + revision.INDEX_SQL.replace(" CONCURRENTLY", ""))
        changes = {'overall_score': 0.12345, 'scored_at': '2026-10-18T00:00:01+00:00', 'needs_human_review': True,
                   'trigger_codes': ['other'], 'dimension_scores': {'quality': 0.7}, 'scoring_protocol': 'moves_v1'}
        if corruption == 'legacy_protocol_omitted':
            # A stored legacy report omits its protocol; the backfill reads the missing key as legacy.
            del score['scoring_protocol']
            connection.execute(text("UPDATE score_results SET scoring_protocol = 'legacy' WHERE id = :id"),
                               {'id': score['id']})
        elif corruption in changes:
            score[corruption] = changes[corruption]
        elif corruption == 'missing_result':
            score['id'] = str(uuid4())
        elif corruption == 'other_session':
            score['id'] = connection.scalar(text('SELECT id FROM score_results WHERE session_id = :id'), {'id': other})
        connection.execute(text("UPDATE reports SET payload = json_build_object('score_result', cast(:score AS json)) WHERE session_id = :id"),
                           {'score': json.dumps(score), 'id': sid})
        connection.execute(text("SELECT set_config('aiw.hot_json_batch', '0', true)"))
        connection.exec_driver_sql(revision.BACKFILL_SQL)
        if corruption in {None, 'legacy_protocol_omitted'}:
            connection.exec_driver_sql(revision.NOT_NULL_SQL)
        else:
            with pytest.raises(DBAPIError, match=r'hot-json-columns: 1 reports differ from their score result; repair '
                                                 rf'these rows. Reports, by session ID: {sid}\.'):
                connection.exec_driver_sql(revision.NOT_NULL_SQL)
        db.rollback()


@pytest.mark.parametrize('deployment', ['alembic', 'one_shot'])
def test_rows_of_an_unbound_tenant_fail_validation_under_forced_rls(client, deployment):
    from helpers import create_frozen_session

    create_frozen_session(tenant_id='tenant_a')
    revision = migration()
    owner = 'hot_json_' + uuid4().hex
    with SessionLocal() as db:
        connection = db.connection()
        downgraded(connection, revision)
        # Hide the registry entry without removing tenant-owned sessions.
        as_owner(connection, owner, isolated=True)
        with pytest.raises(DBAPIError, match=r'column "instrument_case_id" of relation "sessions" contains null values'):
            if deployment == 'alembic':
                upgrade(connection, revision)
            else:
                for name in ONE_SHOTS:
                    run_one_shot(connection, name)
        db.rollback()


@pytest.mark.parametrize('writer', ['session', 'assessment'])
def test_session_launch_writers_populate_frozen_case_columns(client, admin_headers, writer):
    from test_employer_read_models import _assessment_family, _create_assessment_run

    if writer == 'session':
        family = _assessment_family()
        response = client.post('/v1/sessions', headers=admin_headers,
                               json={'task_family_id': str(family.id), 'candidate_id': 'candidate_1'})
        assert response.status_code == 201, response.text
        sid, tenant = response.json()['id'], 'tenant_a'
    else:
        run = _create_assessment_run(client, admin_headers, 'Projection test', 'Participant', 'synthetic@example.test')
        sid, tenant = run['participant']['session_id'], 'tenant_a'
    with SessionLocal() as db:
        row = db.get(SessionModel, sid)
        case = row.instrument_snapshot['case']
        assert row.tenant_id == case['tenant_id'] == tenant
        assert row.instrument_case_id == str(UUID(case['id']))
        assert row.instrument_case_title == case['title']
        assert row.instrument_assessment_format == case['assessment_format']
