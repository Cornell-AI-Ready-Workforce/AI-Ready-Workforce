"""Upgrade historical assignments without losing any copy's earliest provenance."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
import os
import subprocess
import sys
from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.orm import Session
from app.models.organizations import OrganizationModel
from app.models.assessments import AssessmentRunModel
from tests_tenancy_postgres.test_scenario_revisions_rls import _seed_family

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


@pytest.mark.parametrize('nondefault', [None, 'mode', 'copy'])
def test_backfill_keeps_earliest_assignment_and_only_default_data_downgrades(postgres_admin_url, nondefault):
    name = 'assignment_migration_' + uuid4().hex[:12]
    url = make_url(postgres_admin_url).set(database=name).render_as_string(hide_password=False)
    admin = create_engine(postgres_admin_url, isolation_level='AUTOCOMMIT')
    engine = create_engine(url)
    api = Path(__file__).resolve().parents[1]
    config = Config(str(api / 'alembic.ini'))
    config.set_main_option('script_location', str(api / 'alembic'))
    config.attributes['database_url_override'] = url
    try:
        with admin.connect() as db:
            db.execute(text(f'CREATE DATABASE "{name}"'))
        command.upgrade(config, '20261110_0002_job_idempotency')
        tenant = 'migration-' + uuid4().hex[:10]
        with Session(engine) as db:
            db.add(OrganizationModel(id=tenant, slug=tenant, name='Migration fixture', kind='internal'))
            db.commit()
        families = [_seed_family(engine, tenant) for _ in range(3)]
        now = datetime.now(timezone.utc)
        expected = []
        with Session(engine) as db:
            for family, version in zip(families, (2, 3, 4)):
                run_id, assignment_id = str(uuid4()), str(uuid4())
                db.add(AssessmentRunModel(id=run_id, organization_id=tenant, task_family_id=family, attempt_keys=['attempt_1'],
                    policy={}, title='Historical copy', status='active'))
                db.flush()
                for index, source_version in enumerate((version, version + 100)):
                    identity = assignment_id if index == 0 else str(uuid4())
                    db.execute(text('''INSERT INTO scenario_assignments
                       (id, tenant_id, scenario_id, scenario_slug, scenario_name, source_version, task_family_id,
                        run_id, task_count, total_minutes, assigned_by, assigned_at, removed_at, idempotency_key)
                       VALUES (:id,:tenant,:scenario,'historical','Historical',:version,:family,:run,1,30,
                               'migration-fixture',:at,:removed,:key)'''),
                        {'id': identity, 'tenant': tenant, 'scenario': families[0], 'version': source_version,
                         'family': family, 'run': run_id, 'at': now + timedelta(seconds=index),
                         'removed': now + timedelta(seconds=2), 'key': identity})
                expected.append((family, assignment_id, version, version))
            db.commit()
        command.upgrade(config, 'head')
        with engine.connect() as db:
            assert db.scalar(text('SELECT count(*) FROM scenario_assignments WHERE mode=\'pinned\'')) == 6
            rows = db.execute(text('SELECT task_family_id, assignment_id, source_version, family_version FROM scenario_copies')).all()
            assert sorted(map(tuple, rows)) == sorted(expected)
            assert db.scalar(text("SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE relname='scenario_copies'")) is True
        result = subprocess.run([sys.executable, 'apps/api/scripts/check_migration_head.py'],
            env={**os.environ, 'AIW_DATABASE_URL': url, 'AIW_DATABASE_OWNER_URL': url}, capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr
        if nondefault:
            with engine.begin() as db:
                if nondefault == 'mode':
                    db.execute(text("UPDATE scenario_assignments SET mode='follow_latest' WHERE id=:id"), {'id': expected[0][1]})
                else:
                    db.execute(text('UPDATE scenario_copies SET family_version=99 WHERE task_family_id=:id'), {'id': families[0]})
            with pytest.raises(RuntimeError, match='Refusing to discard populated assignment modes'):
                command.downgrade(config, '20261110_0002_job_idempotency')
        else:
            command.downgrade(config, '20261110_0002_job_idempotency')
            with engine.connect() as db:
                assert db.scalar(text('SELECT count(*) FROM scenario_assignments')) == 6
                assert db.scalar(text("SELECT to_regclass('scenario_copies')")) is None
            command.upgrade(config, 'head')
            with engine.connect() as db:
                assert db.scalar(text('SELECT count(*) FROM scenario_copies')) == 3
    finally:
        engine.dispose()
        with admin.connect() as db:
            db.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
