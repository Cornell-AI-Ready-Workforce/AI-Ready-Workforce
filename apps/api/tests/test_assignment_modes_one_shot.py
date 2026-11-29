"""The production one-shot equals Alembic under forced RLS on a temporary database."""
from datetime import datetime, timedelta, timezone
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
from tests_tenancy_postgres.test_scenario_revisions_rls import _seed_family

ROOT = Path(__file__).resolve().parents[3]
PRIOR = '20261110_0002_job_idempotency'
TARGET = '20261110_0003_assignment_modes'


def _schema(connection):
    queries = {
        'columns': """SELECT table_name,column_name,data_type,character_maximum_length,is_nullable,column_default
            FROM information_schema.columns WHERE table_schema='public'
              AND table_name IN ('scenario_assignments','scenario_copies') ORDER BY table_name,ordinal_position""",
        'constraints': """SELECT conrelid::regclass::text,conname,pg_get_constraintdef(oid)
            FROM pg_constraint WHERE conrelid IN ('scenario_assignments'::regclass,'scenario_copies'::regclass)
            ORDER BY 1,2""",
        'indexes': """SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='public'
            AND tablename IN ('scenario_assignments','scenario_copies') ORDER BY 1,2""",
        'rls': """SELECT relname,relrowsecurity,relforcerowsecurity FROM pg_class
            WHERE oid IN ('scenario_assignments'::regclass,'scenario_copies'::regclass) ORDER BY 1""",
        'policies': """SELECT tablename,policyname,permissive,roles,cmd,qual,with_check FROM pg_policies
            WHERE schemaname='public' AND tablename IN ('scenario_assignments','scenario_copies') ORDER BY 1,2""",
        'grants': """SELECT grantee,privilege_type FROM information_schema.role_table_grants
            WHERE table_schema='public' AND table_name='scenario_copies' ORDER BY 1,2""",
    }
    return {key: connection.execute(text(query)).all() for key, query in queries.items()}


def _copies(connection, tenants):
    rows = []
    for tenant in tenants:
        connection.execute(text("SELECT set_config('app.current_tenant_id', :tenant, true)"), {'tenant': tenant})
        rows.extend(connection.execute(text('SELECT * FROM scenario_copies ORDER BY task_family_id')).all())
    connection.execute(text("SELECT set_config('app.current_tenant_id', '', true)"))
    return rows


def test_one_shot_matches_alembic_schema_backfill_and_refuses_wrong_heads(client):
    sql = (ROOT / 'deploy/aws/one-shots/assignment-modes.sql').read_text()
    forward = sql.replace('BEGIN;\n', '', 1).rsplit('COMMIT;', 1)[0]
    spec = importlib.util.spec_from_file_location('assignment_modes_migration',
        ROOT / 'apps/api/alembic/versions/20261110_0003_assignment_modes.py')
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == PRIOR
    from app.db.session import engine
    name = 'assignment_one_shot_' + uuid4().hex[:12]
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
        tenants = ['one-shot-a', 'one-shot-b']
        with target.begin() as connection:
            for tenant in tenants:
                connection.execute(text("INSERT INTO organizations (id,slug,name,kind,created_at,updated_at) "
                    "VALUES (:id,:id,'One-shot fixture','internal',now(),now())"), {'id': tenant})
        expected = []
        for index, tenant in enumerate(tenants):
            family = _seed_family(target, tenant)
            run, first = str(uuid4()), str(uuid4())
            now = datetime(2026, 11, 10, tzinfo=timezone.utc)
            with target.begin() as connection:
                connection.execute(text("""INSERT INTO assessment_runs
                    (id,tenant_id,task_family_id,title,status,panel_study,attempt_keys,policy,created_at,updated_at)
                    VALUES (:id,:tenant,:family,'Historical','active',false,'["attempt_1"]','{}',:now,:now)"""),
                    {'id': run, 'tenant': tenant, 'family': family, 'now': now})
                for interval in range(2):
                    connection.execute(text("""INSERT INTO scenario_assignments
                        (id,tenant_id,scenario_id,scenario_slug,scenario_name,source_version,task_family_id,run_id,
                         task_count,assigned_by,assigned_at,removed_at,idempotency_key)
                        VALUES (:id,:tenant,:family,'historical','Historical',:version,:family,:run,1,
                                'fixture',:at,:removed,:id)"""),
                        {'id': first if interval == 0 else str(uuid4()), 'tenant': tenant, 'family': family,
                         'version': index + 2 + interval * 10, 'run': run, 'at': now + timedelta(seconds=interval),
                         'removed': now + timedelta(seconds=2)})
            expected.append((tenant, family, first, index + 2, index + 2, now, 'fixture'))
        with target.connect() as connection:
            owner = 'assignment_modes_owner_' + uuid4().hex
            connection.execute(text(f'CREATE ROLE {owner} NOSUPERUSER NOBYPASSRLS'))
            connection.execute(text(f'GRANT USAGE, CREATE ON SCHEMA public TO {owner}'))
            connection.execute(text(f'ALTER TABLE scenario_assignments OWNER TO {owner}'))
            connection.execute(text(f'GRANT SELECT ON organizations TO {owner}'))
            connection.execute(text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON alembic_version TO {owner}'))
            connection.execute(text(f'SET LOCAL ROLE {owner}'))
            connection.execute(text("SELECT set_config('app.current_tenant_id', '', true)"))
            assert connection.execute(text('SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user')).one() == (False, False)
            with connection.begin_nested() as comparison:
                with Operations.context(MigrationContext.configure(connection, environment_context=SimpleNamespace(config=config))):
                    migration.upgrade()
                schema = _schema(connection)
                assert _copies(connection, tenants) == expected
                comparison.rollback()
            def run():
                connection.connection.driver_connection.execute(forward, prepare=False)
            for versions in ([], ['wrong'], [PRIOR, 'another-head']):
                with pytest.raises(psycopg.Error, match=f'alembic_version was not {PRIOR}'), connection.begin_nested():
                    connection.execute(text('DELETE FROM alembic_version'))
                    for version in versions:
                        connection.execute(text('INSERT INTO alembic_version VALUES (:version)'), {'version': version})
                    run()
            run()
            assert _schema(connection) == schema
            assert _copies(connection, tenants) == expected
            assert connection.scalar(text('SELECT count(*) FROM scenario_copies')) == 0
            assert connection.scalar(text('SELECT version_num FROM alembic_version')) == TARGET
            assert connection.scalar(text('SHOW lock_timeout')) == '5s'
            assert connection.scalar(text('SHOW statement_timeout')) == '1min'
            connection.rollback()
    finally:
        target.dispose()
        if created:
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()
