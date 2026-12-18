"""The tryout-keys production one-shot and its reverse equal Alembic under forced RLS on a temporary database."""
from datetime import datetime, timezone
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
import psycopg
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from tests_tenancy_postgres.test_scenario_revisions_rls import _seed_family

ROOT = Path(__file__).resolve().parents[3]
PRIOR = '20261209_0003_dispatch_summary'
TARGET = '20261217_0001_tryout_keys'
ONE_SHOTS = ROOT / 'deploy/aws/one-shots'


def _body(name):
    return (ONE_SHOTS / name).read_text().replace('BEGIN;\n', '', 1).rsplit('COMMIT;', 1)[0]


def _schema(connection):
    queries = {
        'columns': """SELECT column_name,data_type,character_maximum_length,is_nullable,column_default
            FROM information_schema.columns WHERE table_schema='public' AND table_name='scenario_assignments'
            ORDER BY ordinal_position""",
        'constraints': """SELECT conname,pg_get_constraintdef(oid) FROM pg_constraint
            WHERE conrelid='scenario_assignments'::regclass ORDER BY 1""",
        'indexes': """SELECT indexname,indexdef FROM pg_indexes
            WHERE schemaname='public' AND tablename='scenario_assignments' ORDER BY 1""",
        'rls': """SELECT relrowsecurity,relforcerowsecurity FROM pg_class WHERE oid='scenario_assignments'::regclass""",
        'policies': """SELECT policyname,permissive,roles,cmd,qual,with_check FROM pg_policies
            WHERE schemaname='public' AND tablename='scenario_assignments' ORDER BY 1""",
        'grants': """SELECT grantee,privilege_type FROM information_schema.role_table_grants
            WHERE table_schema='public' AND table_name='scenario_assignments' ORDER BY 1,2""",
    }
    return {key: connection.execute(text(query)).all() for key, query in queries.items()}


def _set_key(connection, tenant, assignment, key):
    connection.execute(text("SELECT set_config('app.current_tenant_id', :tenant, true)"), {'tenant': tenant})
    connection.execute(text('UPDATE scenario_assignments SET tryout_key = :key WHERE id = :id'), {'key': key, 'id': assignment})
    connection.execute(text("SELECT set_config('app.current_tenant_id', '', true)"))


def _refuses(connection, run, versions, match):
    with pytest.raises(psycopg.Error, match=match), connection.begin_nested():
        connection.execute(text('DELETE FROM alembic_version'))
        for version in versions:
            connection.execute(text('INSERT INTO alembic_version VALUES (:version)'), {'version': version})
        run()


def test_one_shot_and_reverse_match_alembic_and_refuse_wrong_heads(client):
    spec = importlib.util.spec_from_file_location('tryout_keys_migration',
        ROOT / 'apps/api/alembic/versions/20261217_0001_tryout_keys.py')
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert (migration.revision, migration.down_revision) == (TARGET, PRIOR)
    from app.db.session import engine
    name = 'tryout_one_shot_' + uuid4().hex[:12]
    admin = create_engine(engine.url.set(database='postgres'), isolation_level='AUTOCOMMIT')
    url = engine.url.set(database=name)
    target = create_engine(url)
    config = Config(str(ROOT / 'apps/api/alembic.ini'))
    config.set_main_option('script_location', str(ROOT / 'apps/api/alembic'))
    config.attributes['database_url_override'] = url.render_as_string(hide_password=False)
    created = False
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        created = True
        command.upgrade(config, PRIOR)
        tenants = ['tryout-shot-a', 'tryout-shot-b']
        assignments = {}
        now = datetime(2026, 12, 17, tzinfo=timezone.utc)
        with target.begin() as connection:
            for tenant in tenants:
                connection.execute(text("INSERT INTO organizations (id,slug,name,kind,created_at,updated_at) "
                    "VALUES (:id,:id,'One-shot fixture','internal',now(),now())"), {'id': tenant})
        for tenant in tenants:
            family, run = _seed_family(target, tenant), str(uuid4())
            active, removed = str(uuid4()), str(uuid4())
            with target.begin() as connection:
                connection.execute(text("""INSERT INTO assessment_runs
                    (id,tenant_id,task_family_id,title,status,panel_study,attempt_keys,policy,created_at,updated_at)
                    VALUES (:id,:tenant,:family,'Practice','active',false,'["attempt_1"]','{}',:now,:now)"""),
                    {'id': run, 'tenant': tenant, 'family': family, 'now': now})
                for assignment, removed_at in ((removed, now), (active, None)):
                    connection.execute(text("""INSERT INTO scenario_assignments
                        (id,tenant_id,scenario_id,scenario_slug,scenario_name,source_version,task_family_id,run_id,
                         task_count,assigned_by,assigned_at,removed_at,idempotency_key)
                        VALUES (:id,:tenant,:family,'public-notice','Practice',1,:family,:run,1,'fixture',:now,:removed,:id)"""),
                        {'id': assignment, 'tenant': tenant, 'family': family, 'run': run, 'now': now, 'removed': removed_at})
            assignments[tenant] = (active, removed)
        with target.connect() as connection:
            owner = 'tryout_keys_owner_' + uuid4().hex
            connection.execute(text(f'CREATE ROLE {owner} NOSUPERUSER NOBYPASSRLS'))
            connection.execute(text(f'GRANT USAGE, CREATE ON SCHEMA public TO {owner}'))
            connection.execute(text(f'ALTER TABLE scenario_assignments OWNER TO {owner}'))
            connection.execute(text(f'GRANT SELECT ON organizations TO {owner}'))
            connection.execute(text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON alembic_version TO {owner}'))
            connection.execute(text(f'SET LOCAL ROLE {owner}'))
            connection.execute(text("SELECT set_config('app.current_tenant_id', '', true)"))
            assert connection.execute(text('SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user')).one() == (False, False)
            # The owner role sees no assignment without a tenant, so the reverse count must bind each tenant.
            assert connection.scalar(text('SELECT count(*) FROM scenario_assignments')) == 0
            prior = _schema(connection)
            with connection.begin_nested() as comparison:
                with Operations.context(MigrationContext.configure(connection, environment_context=SimpleNamespace(config=config))):
                    migration.upgrade()
                upgraded = _schema(connection)
                comparison.rollback()
            assert upgraded != prior

            def forward():
                connection.connection.driver_connection.execute(_body('tryout-keys.sql'), prepare=False)

            def reverse():
                connection.connection.driver_connection.execute(_body('tryout-keys-reverse.sql'), prepare=False)

            for versions in ([], ['wrong'], [TARGET], [PRIOR, 'another-head']):
                _refuses(connection, forward, versions, f'alembic_version was not {PRIOR} before this one-shot')
            forward()
            assert _schema(connection) == upgraded
            assert connection.scalar(text('SELECT version_num FROM alembic_version')) == TARGET
            assert connection.scalar(text('SHOW lock_timeout')) == '5s'
            assert connection.scalar(text('SHOW statement_timeout')) == '1min'

            # Partial unique index: one active key per tenant; a removed row and another tenant may repeat it.
            (active_a, removed_a), (active_b, _) = assignments[tenants[0]], assignments[tenants[1]]
            _set_key(connection, tenants[0], removed_a, 'public-notice')
            _set_key(connection, tenants[1], active_b, 'public-notice')
            _set_key(connection, tenants[0], active_a, 'public-notice')
            with pytest.raises(IntegrityError, match='uq_active_tryout_key'), connection.begin_nested():
                connection.execute(text("SELECT set_config('app.current_tenant_id', :tenant, true)"), {'tenant': tenants[0]})
                connection.execute(text("""INSERT INTO scenario_assignments
                    (id,tenant_id,scenario_id,scenario_slug,scenario_name,source_version,task_family_id,run_id,
                     task_count,assigned_by,assigned_at,idempotency_key,tryout_key)
                    SELECT :id,tenant_id,:id,scenario_slug,scenario_name,source_version,task_family_id,run_id,
                           task_count,assigned_by,assigned_at,:id,tryout_key FROM scenario_assignments WHERE id=:active"""),
                    {'id': str(uuid4()), 'active': active_a})

            for versions in ([], ['wrong'], [PRIOR], [TARGET, 'another-head']):
                _refuses(connection, reverse, versions, f'alembic_version was not {TARGET} before this one-shot')
            _refuses(connection, reverse, [TARGET], 'tryout-keys-reverse: 2 active assignments hold a tryout key')
            _set_key(connection, tenants[0], active_a, None)
            _set_key(connection, tenants[1], active_b, None)
            reverse()
            assert _schema(connection) == prior
            assert connection.scalar(text('SELECT version_num FROM alembic_version')) == PRIOR
            connection.rollback()
    finally:
        target.dispose()
        if created:
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()
