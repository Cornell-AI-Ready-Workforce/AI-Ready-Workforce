"""assignment-names.sql corrects only stale active follow-latest names, as a role that forced RLS binds."""
from pathlib import Path
import re
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

from tests.rubric_backfill_fixtures import Seed
from tests_tenancy_postgres.test_rubric_owner_backfill_rls import _body

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def _assignment(seed, tenant, family, saved, title, *, mode='follow_latest', removed=False):
    run, assignment = str(uuid4()), str(uuid4())
    seed.conn.execute(text("""INSERT INTO assessment_runs (id,tenant_id,task_family_id,title,status,panel_study,
        attempt_keys,policy,created_at,updated_at) VALUES (:id,:tenant,:family,:title,'active',false,
        '["attempt_1"]','{}',:now,:now)"""),
        {'id': run, 'tenant': tenant, 'family': family, 'title': title, 'now': seed.now})
    seed.conn.execute(text("""INSERT INTO scenario_assignments (id,tenant_id,scenario_id,scenario_slug,scenario_name,
        source_version,mode,task_family_id,run_id,task_count,assigned_by,assigned_at,removed_at,idempotency_key)
        VALUES (:id,:tenant,:scenario,'seed',:saved,1,:mode,:family,:run,1,'operator',:now,:removed,:id)"""),
        {'id': assignment, 'tenant': tenant, 'scenario': str(uuid4()), 'saved': saved, 'mode': mode, 'family': family,
         'run': run, 'now': seed.now, 'removed': seed.now if removed else None})
    return assignment, run


def _state(conn, tenants):
    return {row[0]: (row[1], row[2]) for row in conn.execute(text("""SELECT a.id, a.scenario_name, r.title
        FROM scenario_assignments a JOIN assessment_runs r ON r.id = a.run_id WHERE a.tenant_id = ANY(:tenants)"""),
        {'tenants': tenants})}


def test_names_follow_the_current_copy_under_forced_rls(owner_engine, runtime_role_url):
    role = make_url(runtime_role_url).username
    tenants = sorted(f'tenant_names_{uuid4().hex[:8]}' for _ in range(2))
    with owner_engine.connect() as conn, conn.begin() as transaction:
        seed = Seed(conn)
        for tenant in tenants:
            seed.org(tenant)
        # The seeded copy's case title is 'Case'.
        family_a, family_b = (seed.family(tenant, seed.rubric(tenant)) for tenant in tenants)
        stale, stale_run = _assignment(seed, tenants[0], family_a, 'Old', 'Old')
        custom, custom_run = _assignment(seed, tenants[1], family_b, 'Old', 'Spring cohort')
        _assignment(seed, tenants[1], family_b, 'Case', 'Case')
        _assignment(seed, tenants[0], family_a, 'Old', 'Old', mode='pinned')
        _assignment(seed, tenants[0], family_a, 'Old', 'Old', removed=True)
        before = _state(conn, tenants)
        digests = []

        def run(name, approved=''):
            conn.exec_driver_sql(f'SET LOCAL ROLE "{role}"')
            assert conn.scalar(text('SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user')) is False
            # SET TRANSACTION READ ONLY cannot be undone inside this shared transaction.
            lines, driver = [], conn.connection.driver_connection
            handler = lambda diagnostic: lines.append(diagnostic.message_primary)
            driver.add_notice_handler(handler)
            # The driver call matches the release runner: no parameters, so % needs no escape.
            sql = re.sub(r"(approved constant text := ')[0-9a-f]{32}'", rf"\g<1>{approved}'", _body(name))
            try:
                with conn.begin_nested():
                    driver.execute(sql.replace('SET TRANSACTION READ ONLY;\n', ''), prepare=False)
            finally:
                driver.remove_notice_handler(handler)
                conn.exec_driver_sql('RESET ROLE')
            digests.append(lines[-1].rsplit(' ', 1)[1])
            return [line for line in lines if any(tenant in line for tenant in tenants)]

        expected = [f'tenant {tenants[0]} assignment {stale} run {stale_run} name "Old" -> "Case"; run title changes',
                    f'tenant {tenants[1]} assignment {custom} run {custom_run} name "Old" -> "Case"; run title stays']
        assert run('assignment-names-read.sql') == [f'assignment-names-read: {line}' for line in expected]
        assert _state(conn, tenants) == before
        approved = digests[0]
        # A copy renamed after the approval changes the list, so no row changes.
        conn.execute(text("UPDATE case_specs SET title = 'Later' WHERE tenant_id = :tenant"), {'tenant': tenants[1]})
        with pytest.raises(psycopg.errors.RaiseException, match='differ from the approved list; nothing changed'):
            run('assignment-names.sql', approved)
        assert _state(conn, tenants) == before
        conn.execute(text("UPDATE case_specs SET title = 'Case' WHERE tenant_id = :tenant"), {'tenant': tenants[1]})
        # Two renames that read the same when their names are joined give different digests.
        for saved, current in (('A', 'B|C'), ('A|B', 'C')):
            conn.execute(text('UPDATE scenario_assignments SET scenario_name = :saved WHERE id = :id'), {'saved': saved, 'id': custom})
            conn.execute(text('UPDATE case_specs SET title = :title WHERE tenant_id = :tenant'), {'title': current, 'tenant': tenants[1]})
            run('assignment-names-read.sql')
        assert digests[-1] != digests[-2]
        conn.execute(text("UPDATE scenario_assignments SET scenario_name = 'Old' WHERE id = :id"), {'id': custom})
        conn.execute(text("UPDATE case_specs SET title = 'Case' WHERE tenant_id = :tenant"), {'tenant': tenants[1]})
        assert run('assignment-names.sql', approved) == [f'assignment-names: {line}' for line in expected]
        assert _state(conn, tenants) == {**before, stale: ('Case', 'Case'), custom: ('Case', 'Spring cohort')}
        assert run('assignment-names-read.sql') == []
        transaction.rollback()


def test_the_read_file_cannot_write():
    sql = (Path(__file__).resolve().parents[3] / 'deploy/aws/one-shots/assignment-names-read.sql').read_text()
    assert 'SET TRANSACTION READ ONLY;' in sql and sql.rstrip().endswith('ROLLBACK;')
    assert 'UPDATE ' not in sql
