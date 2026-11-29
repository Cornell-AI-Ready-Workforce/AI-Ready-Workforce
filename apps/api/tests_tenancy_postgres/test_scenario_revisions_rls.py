"""Scenario bundle revisions under the runtime role: operator-only, append-only, and safe under concurrency."""

import os
import subprocess
import sys
import textwrap
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def _scope(conn, tenant_id: str, actor_type: str) -> None:
    conn.execute(text("SELECT set_config('app.current_tenant_id', :tenant, true), set_config('app.actor_type', :actor, true)"),
                 {"tenant": tenant_id, "actor": actor_type})


def _seed_family(owner_engine: Engine, tenant_id: str) -> str:
    case_id, family_id, now = str(uuid4()), str(uuid4()), datetime.now(timezone.utc)
    with owner_engine.begin() as conn:
        _scope(conn, tenant_id, "operator")
        conn.execute(text("""INSERT INTO case_specs (id, tenant_id, title, scenario, artifacts, metrics, allowed_tools,
            simulator_block_ids, simulator_tool_ids, status, version, assessment_format, datasets, parts,
            blueprint_summary, blueprint_validation, created_at, updated_at) VALUES (:id, :tenant, 'Seed', 'Seed',
            '[]'::json, '[]'::json, '[]'::json, '[]'::json, '[]'::json, 'draft', 'v1', 'analysis_simulation',
            '[]'::json, '[]'::json, '{}'::json, '{}'::json, :now, :now)"""), {"id": case_id, "tenant": tenant_id, "now": now})
        conn.execute(text("""INSERT INTO task_families (id, tenant_id, case_id, variants, rubric_id, status,
            template_lifecycle_status, version, generation_diagnostics, scoring_config, validity_review,
            governance_policy) VALUES (:id, :tenant, :case, '[]'::json, 'rubric_seed', 'published', 'active', 1,
            '{}'::json, '{}'::json, '{}'::json, '{}'::json)"""), {"id": family_id, "tenant": tenant_id, "case": case_id})
    return family_id


def _insert(conn, tenant_id: str, family_id: str, version: int = 1):
    return conn.execute(text("""INSERT INTO scenario_revisions (id, tenant_id, task_family_id, version, digest, bundle,
        actor_subject, created_at) VALUES (:id, :tenant, :family, :version, :digest, '{}', 'operator@cornell.edu', now())"""),
        {"id": str(uuid4()), "tenant": tenant_id, "family": family_id, "version": version, "digest": "0" * 64})


def _count(engine: Engine, tenant_id: str, actor_type: str) -> int:
    with engine.begin() as conn:
        _scope(conn, tenant_id, actor_type)
        return conn.execute(text("SELECT count(*) FROM scenario_revisions")).scalar_one()


def test_revisions_are_visible_and_writable_only_to_operators_and_never_change(owner_engine, runtime_engine):
    library, other = "library_" + uuid4().hex[:12], "other_" + uuid4().hex[:12]
    family_id = _seed_family(owner_engine, library)
    with owner_engine.begin() as conn:
        forced = conn.execute(text("SELECT relrowsecurity AND relforcerowsecurity FROM pg_class "
                                   "WHERE relname = 'scenario_revisions'")).scalar_one()
    assert forced is True
    with runtime_engine.begin() as conn:
        _scope(conn, library, "operator")
        _insert(conn, library, family_id)
    assert _count(runtime_engine, library, "operator") == 1
    # Library staff share the tenant but never see or append bundle history.
    assert _count(runtime_engine, library, "staff") == 0
    assert _count(runtime_engine, other, "operator") == 0
    assert _count(runtime_engine, "", "operator") == 0
    for tenant, actor, row_tenant in ((library, "staff", library), (other, "operator", library)):
        with pytest.raises(DBAPIError, match="row-level security"), runtime_engine.begin() as conn:
            _scope(conn, tenant, actor)
            _insert(conn, row_tenant, family_id, version=2)
    for statement in ("UPDATE scenario_revisions SET digest = repeat('1', 64)", "DELETE FROM scenario_revisions"):
        with pytest.raises(ProgrammingError, match="permission denied"), runtime_engine.begin() as conn:
            _scope(conn, library, "operator")
            conn.execute(text(statement))
    # The family exists, but in another tenant: only the tenant part of the composite FK refuses it.
    other_family = _seed_family(owner_engine, other)
    with pytest.raises(IntegrityError, match="fk_scenario_revision_family"), runtime_engine.begin() as conn:
        _scope(conn, library, "operator")
        _insert(conn, library, other_family)
    with pytest.raises(IntegrityError, match="uq_scenario_revision_version"), runtime_engine.begin() as conn:
        _scope(conn, library, "operator")
        _insert(conn, library, family_id)
    assert _count(runtime_engine, library, "operator") == 1


def test_concurrent_imports_pushes_and_assignment_stay_consistent(runtime_role_url):
    script = textwrap.dedent("""
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier, Event, Thread
        from uuid import uuid4
        from fastapi.testclient import TestClient
        from sqlalchemy import func, select
        from app.main import app
        from app.core.principal_context import PrincipalContext, with_principal
        from app.db.session import SessionLocal
        from app.models.assessments import AssessmentRunModel, ScenarioAssignmentModel, ScenarioRevisionModel
        from app.services import scenarios
        from app.models.instruments import SourcePackModel, TaskFamilyModel
        from scenario_bundle_fixtures import BUNDLES, material, smoke_bundle
        from test_ws23_organizations import create_org

        client = TestClient(app)
        token = client.post('/v1/auth/operator-token', json={'email':'operator@cornell.edu','password':'operator-password-test'})
        assert token.status_code == 201, token.text
        headers = {'Authorization': 'Bearer ' + token.json()['access_token']}
        library = client.post('/v1/operator/scenario-library', headers=headers).json()['organization_id']
        # Restricted to this test's organization: other modules share the library and list its open scenarios.
        org = create_org(client, headers, slug='bundle-org-' + uuid4().hex[:8])['organization_id']

        def together(*calls):
            barrier = Barrier(len(calls))
            def run(call):
                barrier.wait(timeout=30)
                return call()
            with ThreadPoolExecutor(len(calls)) as pool:
                return list(pool.map(run, calls))

        def importer(slug, key):
            body = {'slug': slug, 'availability': 'restricted', 'organization_id': org, 'bundle': smoke_bundle()}
            return lambda: client.post(BUNDLES + '/import', headers={**headers, 'Idempotency-Key': key}, json=body)

        def edited(case):
            bundle = smoke_bundle()
            queue = material(bundle, 'escalation_queue')
            queue['content'] = queue['content'].replace('CS-10', case)
            return bundle

        def pusher(scenario_id, expected, case):
            body = {'expected_version': expected, 'bundle': edited(case)}
            return lambda: client.post(f'{BUNDLES}/{scenario_id}/push', headers=headers, json=body)

        def rows(tenant, actor, query):
            with with_principal(PrincipalContext(tenant_id=tenant, user_id='check', actor_type=actor)), SessionLocal() as db:
                return query(db)

        def history(scenario_id):
            return rows(library, 'operator', lambda db: db.scalar(select(func.count()).select_from(
                ScenarioRevisionModel).where(ScenarioRevisionModel.task_family_id == scenario_id)))

        slug, key = 'bundle-' + uuid4().hex[:10], uuid4().hex
        replays = together(importer(slug, key), importer(slug, key))
        assert sorted(r.status_code for r in replays) == [200, 201], [r.text for r in replays]
        scenario_id = replays[0].json()['scenario_id']
        assert replays[1].json()['scenario_id'] == scenario_id and history(scenario_id) == 1

        taken = 'bundle-' + uuid4().hex[:10]
        races = sorted(together(importer(taken, uuid4().hex), importer(taken, uuid4().hex)), key=lambda r: r.status_code)
        assert [r.status_code for r in races] == [201, 409], [r.text for r in races]
        assert races[1].json()['error_code'] == 'scenario_slug_taken'

        pushes = together(pusher(scenario_id, 1, 'CS-12'), pusher(scenario_id, 1, 'CS-13'))
        assert sorted(r.status_code for r in pushes) == [200, 409], [r.text for r in pushes]
        winner = ('CS-12', 'CS-13')[[r.status_code for r in pushes].index(200)]
        assert max(pushes, key=lambda r: r.status_code).json()['error_code'] == 'stale_version'
        assert history(scenario_id) == 2

        assign_key = uuid4().hex
        assign = lambda: client.post(f'/v1/operator/organizations/{org}/scenarios',
            headers={**headers, 'Idempotency-Key': assign_key}, json={'scenario_id': scenario_id, 'mode': 'follow_latest'})
        # Pause the assignment after it loads version 2, commit a push, then let it reach the family lock.
        armed, loaded, resume, result = Event(), Event(), Event(), []
        load_content = scenarios.load_family_content
        def paused_load(*args, **kwargs):
            content = load_content(*args, **kwargs)
            if armed.is_set():
                armed.clear()
                loaded.set()
                assert resume.wait(timeout=60)
            return content
        scenarios.load_family_content = paused_load
        armed.set()
        worker = Thread(target=lambda: result.append(assign()))
        worker.start()
        assert loaded.wait(timeout=60)
        pushed = pusher(scenario_id, 2, 'CS-14')()
        resume.set()
        worker.join(timeout=60)
        scenarios.load_family_content = load_content
        assert pushed.status_code == 200, pushed.text
        stale = result[0]
        assert stale.status_code == 409 and stale.json()['error_code'] == 'scenario_changed', stale.text
        def written(db):
            return [db.scalar(select(func.count()).select_from(model).where(column == org)) for model, column in (
                (ScenarioAssignmentModel, ScenarioAssignmentModel.tenant_id), (AssessmentRunModel, AssessmentRunModel.organization_id))]
        assert rows(org, 'staff', written) == [0, 0]
        assigned = assign()
        assert assigned.status_code == 201, assigned.text
        replays_run_id = assigned.json()['run_id']
        assignment_org_slug = rows(org, 'operator', lambda db: db.get(__import__('app.models.organizations', fromlist=['OrganizationModel']).OrganizationModel, org).slug)
        source_version = assigned.json()['source_version']
        assert source_version == 3

        def copied(db):
            family = db.get(TaskFamilyModel, assigned.json()['task_family_id'])
            pack = db.get(SourcePackModel, family.flow_config['attempts'][0]['source_pack_id'])
            queue = next(item for item in pack.materials if item['id'] == 'escalation_queue')
            return family.version, family.generation_diagnostics['scenario_bundle']['version'], queue['content']

        version, marker_version, queue = rows(org, 'staff', copied)
        # The frozen copy holds exactly the content of the version it records.
        assert version == marker_version == source_version
        assert 'CS-14' in queue and winner not in queue
        # Follow-latest remove: pause while the assignment row is locked, before its audit/commit.
        from app.services import employee_links, assessment_runs, assessment_runs_protocol
        from app.models.assessments import AssessmentParticipantModel
        from app.models.sessions import SessionModel
        from app.services.assessment_runs_lifecycle import create_assessment_participant
        from uuid import UUID
        import csv, io

        def pause_request(module, attribute, predicate, call, racing):
            original = getattr(module, attribute)
            entered, release, results, errors = Event(), Event(), [], []
            def paused(*args, **kwargs):
                if predicate(args, kwargs):
                    entered.set()
                    assert release.wait(30)
                return original(*args, **kwargs)
            def request():
                try:
                    results.append(call())
                except BaseException as error:
                    errors.append(error)
            setattr(module, attribute, paused)
            worker = Thread(target=request)
            worker.start()
            try:
                assert entered.wait(30)
                result = racing()
            finally:
                release.set()
                worker.join(30)
                setattr(module, attribute, original)
            assert not worker.is_alive() and not errors, errors
            return results[0], result

        # Start a second request while removal holds the assignment lock; release it once push starts.
        def race_push(expected, case, table):
            from sqlalchemy import event, text
            from sqlalchemy.engine import Engine
            from time import monotonic
            target, pids, result = Event(), [], []
            def observe(conn, cursor, statement, params, context, many):
                if f'FROM {table}' in statement and 'FOR ' in statement:
                    pids.append(cursor.connection.info.backend_pid)
                    target.set()
            event.listen(Engine, 'before_cursor_execute', observe)
            thread = Thread(target=lambda: result.append(pusher(scenario_id, expected, case)()))
            thread.start()
            try:
                assert target.wait(20), 'Push never reached its target row lock'
                deadline = monotonic() + 20
                while monotonic() < deadline:
                    with SessionLocal() as db:
                        blocked = db.scalar(text("SELECT wait_event_type = 'Lock' FROM pg_stat_activity WHERE pid=:pid"),
                                            {'pid': pids[0]})
                    if blocked:
                        break
                    Event().wait(.01)
                else:
                    raise AssertionError('Push did not wait on the held PostgreSQL row lock')
            finally:
                event.remove(Engine, 'before_cursor_execute', observe)
            return thread, result
        removed, racing = pause_request(scenarios, 'append_operator_audit_in_session',
            lambda a, k: k.get('action') == 'scenario_remove',
            lambda: client.delete(f'/v1/operator/organizations/{org}/scenarios/{scenario_id}', headers=headers),
            lambda: race_push(3, 'CS-15', 'scenario_assignments'))
        thread, results = racing
        thread.join(30)
        assert removed.status_code == 200 and not thread.is_alive() and results[0].status_code == 200
        assert results[0].json()['follow_latest'] == []
        assigned = client.post(f'/v1/operator/organizations/{org}/scenarios',
            headers={**headers, 'Idempotency-Key': uuid4().hex},
            json={'scenario_id': scenario_id, 'mode': 'follow_latest'})
        assert assigned.status_code == 201, assigned.text
        assignment = assigned.json()
        assert assignment['run_id'] == replays_run_id
        old_copy = assignment['task_family_id']
        # Upload owns the run before its batch FK takes assignment KEY SHARE.
        # Push must hold only NO KEY UPDATE on that assignment while it waits for the run.
        uploaded_first, racing = pause_request(assessment_runs_protocol, '_published_task_family', lambda a, k: True,
            lambda: client.post(f'/v1/operator/organizations/{org}/employee-uploads',
                headers={**headers, 'Idempotency-Key': uuid4().hex}, data={'scenario_id': scenario_id},
                files={'file': ('first.csv', b'email\\nfirst@acme.example\\n', 'text/csv')}),
            lambda: race_push(4, 'CS-16', 'assessment_runs'))
        thread, results = racing
        thread.join(30)
        assert uploaded_first.status_code == 201, uploaded_first.text
        assert not thread.is_alive() and results[0].status_code == 200, [r.text for r in results]
        old_copy = rows(org, 'operator', lambda db: db.get(AssessmentRunModel, assignment['run_id']).task_family_id)
        uploaded, racing = pause_request(employee_links, 'append_operator_audit_in_session',
            lambda a, k: k.get('action') == 'employee_upload',
            lambda: client.post(f'/v1/operator/organizations/{org}/employee-uploads',
                headers={**headers, 'Idempotency-Key': uuid4().hex}, data={'scenario_id': scenario_id},
                files={'file': ('race.csv', b'email\\nprobe@acme.example\\n', 'text/csv')}),
            lambda: race_push(5, 'CS-17', 'assessment_runs'))
        thread, results = racing
        thread.join(30)
        assert uploaded.status_code == 201, uploaded.text
        assert not thread.is_alive() and results[0].status_code == 200, [r.text for r in results]
        uploaded_family = rows(org, 'operator', lambda db: db.scalar(select(AssessmentParticipantModel.task_family_id)
            .where(AssessmentParticipantModel.run_id == assignment['run_id'],
                   AssessmentParticipantModel.participant_email == 'probe@acme.example')))
        assert uploaded_family == old_copy
        csv_body = client.get(f"/v1/operator/organizations/{org}/employee-uploads/{uploaded.json()['id']}/links.csv", headers=headers)
        token = next(csv.DictReader(io.StringIO(csv_body.text)))['link'].rsplit('/', 1)[1]
        launched, pushed = pause_request(assessment_runs, 'insert_launch_session', lambda a, k: True,
            lambda: client.post('/v1/assessment-launch', json={'token': token}, headers={'x-aiw-org-slug': assignment_org_slug}),
            lambda: pusher(scenario_id, 6, 'CS-18')())
        assert launched.status_code == 201, launched.text
        assert pushed.status_code == 200, pushed.text
        frozen = rows(org, 'operator', lambda db: db.get(SessionModel, launched.json()['session_id']).instrument_snapshot)
        assert frozen['task_family']['family_version'] == 6
        latest = rows(org, 'operator', lambda db: db.get(AssessmentRunModel, assignment['run_id']).task_family_id)
        assert latest != frozen['task_family']['id']
        print('T7: assign, remove, upload and launch races completed without deadlock')
        print('imports, pushes and assignment consistent; assigned version', source_version)
    """)
    env = {
        **os.environ,
        "AIW_DATABASE_URL": runtime_role_url,
        "AIW_SKIP_STARTUP_PROBE": "false",
        "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
        "AIW_PLATFORM_OPERATOR_EMAILS": '["operator@cornell.edu"]',
        "AIW_PLATFORM_OPERATOR_PASSWORD": "operator-password-test",
        "AIW_APP_BASE_URL": "http://localhost:3024",
        "AIW_MODEL_PROVIDER": "smoke",
        "PYTHONPATH": os.pathsep.join(("apps/api", "apps/api/tests")),
    }
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=180)
    assert result.returncode == 0, result.stdout + result.stderr
    print(result.stdout.strip())
