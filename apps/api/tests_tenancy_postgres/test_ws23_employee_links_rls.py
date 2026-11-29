"""Public employee-link inspection and launch under the non-owner runtime role."""

import os
import subprocess
import sys
import textwrap

import pytest

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_twelve_employee_launches_share_production_pool(runtime_role_url):
    script = textwrap.dedent("""
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from uuid import uuid4

        from fastapi.testclient import TestClient
        from app.core.principal_context import PrincipalContext, with_principal
        from app.db.session import SessionLocal, engine
        from app.main import app
        from app.models.assessments import AssessmentParticipantModel
        from app.schemas.contracts import AssessmentRunPolicy
        from app.services import assessment_runs_lifecycle as runs
        from app.services.org_directory import ensure_organization
        from helpers import create_candidate_workspace_family

        tenant = 'pool_' + uuid4().hex[:12]
        slug = 'pool-' + uuid4().hex[:12]
        ensure_organization(tenant, slug=slug)
        principal = PrincipalContext(tenant_id=tenant, user_id='fixture', actor_type='staff', roles=('admin',))
        with with_principal(principal):
            family = create_candidate_workspace_family(tenant_id=tenant)
            run = runs.create_assessment_run(tenant_id=tenant, title='Pool regression', status_value='active',
                created_by='fixture', task_family_id=family.id, attempt_keys=None,
                policy=AssessmentRunPolicy(condition_assignment='fixed'))
            participants = [runs.create_assessment_participant(tenant_id=tenant, run_id=run.id,
                participant_label='Employee', participant_email=f'pool-{i}@example.test') for i in range(12)]
            with SessionLocal.begin() as db:
                for participant in participants:
                    row = db.get(AssessmentParticipantModel, str(participant.id))
                    row.launch_metadata = {**row.launch_metadata, 'employee_link': True}

        barrier = Barrier(12)
        with TestClient(app) as client:
            def launch(participant):
                barrier.wait(timeout=30)
                return client.post('/v1/assessment-launch', headers={'x-aiw-org-slug': slug},
                    json={'token': participant.start_url.split('token=', 1)[1]})

            with ThreadPoolExecutor(max_workers=12) as executor:
                responses = list(executor.map(launch, participants))
        assert all(response.status_code == 201 for response in responses), [
            (response.status_code, response.text) for response in responses if response.status_code != 201]
        assert len({response.json()['session_id'] for response in responses}) == 12
        assert engine.pool.checkedout() == 0
        print('12/12 employee launches succeeded; pool_size=5, max_overflow=5')
    """)
    env = {
        **os.environ,
        "AIW_DATABASE_URL": runtime_role_url,
        "AIW_DATABASE_POOL_SIZE": "5",
        "AIW_DATABASE_MAX_OVERFLOW": "5",
        "AIW_DATABASE_POOL_TIMEOUT_SECONDS": "10",
        "AIW_SKIP_STARTUP_PROBE": "false",
        "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
        "AIW_ASSESSMENT_TOKEN_SECRET": "a" * 64,
        "AIW_MODEL_PROVIDER": "smoke",
        "AIW_APP_BASE_URL": "http://localhost:3024",
        "AIW_SESSION_EXECUTOR_BACKEND": "local_subprocess",
        "PYTHONPATH": os.pathsep.join(("apps/api", "apps/api/tests")),
    }
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
    print(result.stdout.strip())


def test_employee_token_scope_and_wrong_host_never_create_sessions(runtime_role_url):
    script = textwrap.dedent("""
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from uuid import uuid4

        from fastapi.testclient import TestClient
        from sqlalchemy import select

        from app.core.principal_context import PrincipalContext, with_principal
        from app.db.session import SessionLocal
        from app.main import app
        from app.models.assessments import AssessmentParticipantModel
        from app.models.sessions import SessionModel
        from app.schemas.contracts import AssessmentRunPolicy
        from app.services import assessment_runs_lifecycle as runs
        from app.services.org_directory import ensure_organization
        from helpers import create_candidate_workspace_family

        client = TestClient(app)
        invitations = []
        for prefix in ('a', 'b'):
            tenant = 'employee_' + prefix + uuid4().hex[:10]
            slug = 'employee-' + prefix + uuid4().hex[:10]
            ensure_organization(tenant, slug=slug)
            principal = PrincipalContext(tenant_id=tenant, user_id='fixture', actor_type='staff', roles=('admin',))
            with with_principal(principal):
                family = create_candidate_workspace_family(tenant_id=tenant)
                run = runs.create_assessment_run(tenant_id=tenant, title='Employee links', status_value='active', created_by='fixture', task_family_id=family.id, attempt_keys=None, policy=AssessmentRunPolicy(condition_assignment='fixed'))
                participant = runs.create_assessment_participant(tenant_id=tenant, run_id=run.id, participant_label='Employee', participant_email='private@example.test')
                with SessionLocal.begin() as db:
                    row = db.get(AssessmentParticipantModel, str(participant.id))
                    row.launch_metadata = {**row.launch_metadata, 'employee_link': True}
            invitations.append((principal, slug, participant.start_url.split('token=', 1)[1], str(participant.id)))

        with SessionLocal() as db:
            assert db.scalars(select(AssessmentParticipantModel.id)).all() == []
        for i, (principal, slug, token, participant_id) in enumerate(invitations):
            own = {'x-aiw-org-slug': slug}
            wrong = {'x-aiw-org-slug': invitations[1-i][1]}
            for headers in ({}, wrong):
                assert client.post('/v1/employee-links/inspect', json={'token': token}, headers=headers).status_code == 404
                assert client.post('/v1/assessment-launch', json={'token': token}, headers=headers).status_code == 404
            inspected = client.post('/v1/employee-links/inspect', json={'token': token}, headers=own)
            assert inspected.status_code == 200, inspected.text
            assert inspected.json()['organization']['slug'] == slug
            assert 'private@example.test' not in inspected.text
            with with_principal(principal), SessionLocal() as db:
                assert db.get(AssessmentParticipantModel, invitations[1-i][3]) is None
                assert db.get(AssessmentParticipantModel, participant_id).session_id is None
                assert db.scalars(select(SessionModel.id)).all() == []

        principal, slug, token, participant_id = invitations[0]
        barrier = Barrier(2)
        def launch():
            barrier.wait(timeout=10)
            return runs.launch_assessment_session(token=token, org_slug=slug)[0]
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(launch) for _ in range(2)]
            results = [future.result(timeout=30) for future in futures]
        assert results[0].session_id == results[1].session_id
        with with_principal(principal), SessionLocal() as db:
            live = db.scalars(select(SessionModel).where(SessionModel.status != 'void')).all()
            assert [row.id for row in live] == [str(results[0].session_id)]
            assert db.get(AssessmentParticipantModel, participant_id).session_id == live[0].id
        assert client.post('/v1/assessment-launch', json={'token': token}, headers={'x-aiw-org-slug': invitations[1][1]}).status_code == 404
    """)
    env = {
        **os.environ,
        "AIW_DATABASE_URL": runtime_role_url,
        "AIW_SKIP_STARTUP_PROBE": "false",
        "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
        "AIW_ASSESSMENT_TOKEN_SECRET": "a" * 64,
        "AIW_MODEL_PROVIDER": "smoke",
        "AIW_APP_BASE_URL": "http://localhost:3024",
        "AIW_SESSION_EXECUTOR_BACKEND": "local_subprocess",
        "PYTHONPATH": os.pathsep.join(("apps/api", "apps/api/tests")),
    }
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr


def test_library_assign_upload_download_and_concurrent_first_batch_isolation(runtime_role_url):
    script = textwrap.dedent(r'''
        import csv, io
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from uuid import uuid4
        from fastapi.testclient import TestClient
        from sqlalchemy import select, update
        from sqlalchemy.exc import DBAPIError
        from app.main import app
        from app.core.principal_context import PrincipalContext, PlatformOperatorContext, with_principal
        from app.db.session import SessionLocal
        from app.models.assessments import (
            ScenarioRegistrationModel,
            ScenarioAssignmentModel,
            EmployeeUploadBatchModel,
            EmployeeLinkModel,
            AssessmentParticipantModel,
        )
        from app.models.sessions import SessionModel
        from app.models.events import AuditLogModel, PlatformOperatorAuditLogModel
        from app.services import employee_links
        from test_scenario_library_scripts import run_operator_library_scripts
        from test_ws23_organizations import create_org
        from test_ws23_employee_links import upload_employees

        client = TestClient(app)
        token = client.post('/v1/auth/operator-token', json={'email':'operator@cornell.edu','password':'operator-password-test'})
        assert token.status_code == 201, token.text
        headers = {'Authorization': 'Bearer '+token.json()['access_token']}
        library_tenant = 'library_'+uuid4().hex[:12]
        admin = client.post('/v1/auth/token', headers={'X-Bootstrap-Token':'bootstrap-rls-test'},
            json={'tenant_id':library_tenant,'user_id':'library-test','role':'admin'})
        assert admin.status_code == 201, admin.text
        admin_headers = {'Authorization': 'Bearer '+admin.json()['access_token']}
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from pytest import MonkeyPatch
        with MonkeyPatch.context() as monkeypatch, TemporaryDirectory() as tmp:
            family_id, library_tenant = run_operator_library_scripts(client, headers, monkeypatch, Path(tmp))
        a = create_org(client, headers, slug='employee-a'+uuid4().hex[:8])
        b = create_org(client, headers, slug='employee-b'+uuid4().hex[:8])
        prefix = '/v1/operator/organizations/'
        registration = client.put('/v1/operator/scenarios/'+family_id+'/registration',headers=headers,
            json={'slug':'generator-smoke','availability':'restricted','organization_id':a['organization_id']})
        assert registration.status_code == 200, registration.text
        assert client.get(prefix+b['organization_id']+'/scenario-options',headers=headers).json()['items'] == []
        assert client.post(prefix+b['organization_id']+'/scenarios',headers={**headers,'Idempotency-Key':'b'},json={'scenario_id':family_id}).status_code == 409
        assigned = client.post(prefix+a['organization_id']+'/scenarios',headers={**headers,'Idempotency-Key':'a'},json={'scenario_id':family_id})
        assert assigned.status_code == 201, assigned.text
        assigned = assigned.json()
        retry = client.post(prefix+a['organization_id']+'/scenarios',headers={**headers,'Idempotency-Key':'a'},json={'scenario_id':family_id})
        assert retry.json()['run_id'] == assigned['run_id']
        principals = [PrincipalContext(tenant_id=org['organization_id'],user_id='test',actor_type='staff') for org in (a,b)]
        # Every authoring resource is bound to the server-selected library, even
        # when an operator supplies a real customer's IDs or tenant headers.
        from app.api.v1.endpoints.business_context import create_pack
        from app.core.security import UserContext
        from app.models.instruments import TaskFamilyModel
        from app.models.jobs import JobRunModel
        from app.schemas.intake import BusinessContextPackCreate
        from scripts.mint_variant import load_manifest, build_intake_payload, build_draft_payload
        from helpers import valid_publish_payload
        manifest = load_manifest(Path('examples/assessments/mint-manifests/generator-smoke/manifest.yaml'))
        with with_principal(principals[0]):
            foreign_context = create_pack(BusinessContextPackCreate(**build_intake_payload(manifest)),
                user=UserContext(role='admin',user_id='foreign',organization_id=a['organization_id'],org_slug=a['slug']))
            with SessionLocal.begin() as db:
                foreign_family = db.get(TaskFamilyModel, assigned['task_family_id'])
                foreign_pack = foreign_family.flow_config['attempts'][0]['source_pack_id']
                foreign_job = str(uuid4())
                db.add(JobRunModel(id=foreign_job,tenant_id=a['organization_id'],created_by='foreign',
                    job_type='generate',target_type='business_context_pack',target_id=str(foreign_context.id),
                    status='pending',request_payload={}))
        library_prefix = '/v1/operator/scenario-library'
        operations = [
            ('POST', f'/business-context/packs/{foreign_context.id}/draft-task-family', build_draft_payload(manifest)),
            ('GET', f'/jobs/{foreign_job}', None),
            ('GET', f'/jobs/{foreign_job}/result', None),
            ('GET', f"/task-families/{assigned['task_family_id']}", None),
            ('POST', f"/task-families/{assigned['task_family_id']}/data-pack/validate", None),
            ('POST', f"/task-families/{assigned['task_family_id']}/review", {'decision':'approve'}),
            ('POST', f"/task-families/{assigned['task_family_id']}/publish", valid_publish_payload()),
            ('POST', f"/task-families/{assigned['task_family_id']}/retire", None),
            ('POST', f"/task-families/{assigned['task_family_id']}/preview-session", None),
            ('PATCH', f'/source-packs/{foreign_pack}', {}),
            ('POST', f'/source-packs/{foreign_pack}/approve', {'review_note':'Foreign'}),
        ]
        for method, path, payload in operations:
            blocked = client.request(method, library_prefix+path, json=payload,
                headers={**headers,'Idempotency-Key':'foreign-authoring','x-aiw-tenant-id':a['organization_id']})
            assert blocked.status_code == 404, (path, blocked.text)
        for method, path, payload in [*operations, ('POST','/business-context/packs',build_intake_payload(manifest))]:
            blocked = client.request(method, library_prefix+path, json=payload, headers=admin_headers)
            assert blocked.status_code == 403, (path, blocked.text)
        scoped = client.post(library_prefix+'/business-context/packs',json=build_intake_payload(manifest),
            headers={**headers,'x-aiw-tenant-id':a['organization_id']})
        assert scoped.status_code == 201, scoped.text
        assert scoped.json()['organization_id'] == library_tenant
        # Control-plane metadata is invisible even to library authoring staff.
        for principal in [None, *principals, PrincipalContext(tenant_id=library_tenant,user_id='test',actor_type='staff')]:
            with with_principal(principal), SessionLocal() as db:
                assert db.scalars(select(ScenarioRegistrationModel)).all() == []
        with with_principal(principals[1]), SessionLocal() as db:
            assert db.scalars(select(ScenarioAssignmentModel)).all() == []
        with with_principal(principals[0]), SessionLocal() as db:
            try:
                db.execute(update(ScenarioAssignmentModel).where(ScenarioAssignmentModel.id==assigned['id']).values(tenant_id=b['organization_id']))
                db.commit()
                raise AssertionError('RLS accepted cross-tenant assignment update')
            except DBAPIError:
                db.rollback()
        barrier = Barrier(2)
        def upload(index):
            barrier.wait(timeout=10)
            op = PlatformOperatorContext(subject='operator@cornell.edu')
            with with_principal(op):
                return employee_links.upload_employees(op,a['organization_id'],scenario_id=family_id,file_name='staff.csv',
                    content=b'email\nprivate@acme.example\n',idempotency_key='parallel-'+str(index))
        with ThreadPoolExecutor(max_workers=2) as pool:
            batches = list(pool.map(upload, (1,2)))
        assert sorted(batch.links_issued for batch in batches) == [0,1]
        assert sorted(batch.skipped_duplicate_count for batch in batches) == [0,1]
        assert all(batch.skipped_other_domain_count == 0 for batch in batches)
        batch = next(batch for batch in batches if batch.links_issued)
        download = prefix+a['organization_id']+'/employee-uploads/'+batch.id+'/links.csv'
        response = client.get(download,headers=headers)
        assert response.status_code == 200, response.text
        assert client.get(download,headers=headers).content == response.content
        assert client.get(download.replace(a['organization_id'],b['organization_id']),headers=headers).status_code == 404
        assert client.get(prefix+b['organization_id']+'/employee-uploads',headers=headers).json()['items'] == []
        assert upload_employees(client,headers,b,family_id,key='foreign').status_code == 409
        link = list(csv.DictReader(io.StringIO(response.text)))[0]['link'].rsplit('/',1)[1]
        with with_principal(principals[0]), SessionLocal() as db:
            employee = db.scalar(select(EmployeeLinkModel).where(EmployeeLinkModel.batch_id==batch.id))
            employee_id = employee.participant_id
            assert len(list(db.scalars(select(AssessmentParticipantModel).where(AssessmentParticipantModel.run_id==assigned['run_id'])))) == 1
            assert 'private@acme.example' not in str([row.metadata_json for row in db.scalars(select(AuditLogModel))])
        for principal in (None, principals[1]):
            with with_principal(principal), SessionLocal() as db:
                for model in (ScenarioAssignmentModel, EmployeeUploadBatchModel, EmployeeLinkModel):
                    assert db.scalars(select(model)).all() == []
        for model in (EmployeeUploadBatchModel, EmployeeLinkModel):
            with with_principal(principals[0]), SessionLocal() as db:
                try:
                    db.execute(update(model).values(tenant_id=b['organization_id']))
                    db.commit()
                    raise AssertionError('RLS accepted foreign employee write')
                except DBAPIError:
                    db.rollback()
        for endpoint in ('/v1/employee-links/inspect','/v1/assessment-launch'):
            assert client.post(endpoint,headers={'x-aiw-org-slug':b['slug']},json={'token':link}).status_code == 404
        with with_principal(principals[0]), SessionLocal() as db:
            assert db.get(AssessmentParticipantModel,employee_id).session_id is None
        assert client.delete(prefix+a['organization_id']+'/scenarios/'+family_id,headers=headers).status_code == 200
        assert upload_employees(client,headers,a,family_id,key='removed').status_code == 409
        own = {'x-aiw-org-slug':a['slug']}
        assert client.post('/v1/employee-links/inspect',headers=own,json={'token':link}).status_code == 200
        started = client.post('/v1/assessment-launch',headers=own,json={'token':link})
        assert started.status_code == 201, started.text
        with SessionLocal() as db:
            assert 'private@acme.example' not in str([row.__dict__ for row in db.scalars(select(PlatformOperatorAuditLogModel))])
        # An ordinary staff bearer can use none of the operator catalog paths.
        for path in ('/v1/operator/scenarios', prefix+a['organization_id']+'/scenario-options',prefix+a['organization_id']+'/scenarios',download):
            assert client.get(path,headers=admin_headers).status_code == 403
        # Preview and retire run in the library under the runtime role, never in a customer tenant.
        previewed = client.post(library_prefix+f'/task-families/{family_id}/preview-session',headers=headers)
        assert previewed.status_code == 201, previewed.text
        previewed = previewed.json()
        candidate = {'Authorization':'Bearer '+previewed['access_token'],'x-aiw-org-slug':previewed['organization_slug']}
        assert client.get('/v1/sessions/'+previewed['session_id'],headers=candidate).json()['organization_id'] == library_tenant
        for principal in principals:
            with with_principal(principal), SessionLocal() as db:
                assert db.get(SessionModel, previewed['session_id']) is None
        # A retire that commits while an assignment is between its content read and the
        # customer lock must win: the assignment rereads the lifecycle under the family lock.
        from threading import Event, Thread
        from fastapi import HTTPException
        from app.services import scenarios
        c = create_org(client, headers, slug='employee-c'+uuid4().hex[:8])
        opened = client.put('/v1/operator/scenarios/'+family_id+'/registration',headers=headers,
            json={'slug':'generator-smoke','availability':'all'})
        assert opened.status_code == 200, opened.text
        reached, go, outcome = Event(), Event(), {}
        original_session = scenarios.shared_portal_session
        def paused_session(organization_id, **kwargs):
            if organization_id == c['organization_id']:
                reached.set()
                assert go.wait(timeout=30)
            return original_session(organization_id, **kwargs)
        scenarios.shared_portal_session = paused_session
        # Restore the customer tenant after the library lock, before its next query.
        from sqlalchemy import text
        original_lock, tenant_after_lock = scenarios._lock_library_family, []
        def checked_lock(db, *args, **kwargs):
            family = original_lock(db, *args, **kwargs)
            tenant_after_lock.append(db.scalar(text("SELECT current_setting('app.current_tenant_id', true)")))
            return family
        scenarios._lock_library_family = checked_lock
        def racing_assign():
            op = PlatformOperatorContext(subject='operator@cornell.edu')
            try:
                with with_principal(op):
                    outcome['result'] = scenarios.assign_scenario(op, c['organization_id'], family_id, 'race', ('fixed', 'ai_feedback'))
            except HTTPException as exc:
                outcome['error'] = exc
        racer = Thread(target=racing_assign)
        racer.start()
        assert reached.wait(timeout=30)
        retired = client.post(library_prefix+f'/task-families/{family_id}/retire',headers=headers)
        go.set()
        racer.join(timeout=60)
        scenarios.shared_portal_session = original_session
        scenarios._lock_library_family = original_lock
        assert retired.status_code == 200, retired.text
        assert tenant_after_lock == [c['organization_id']], tenant_after_lock
        assert retired.json()['status'] == 'retired'
        assert 'result' not in outcome, outcome
        assert outcome['error'].status_code == 409
        assert outcome['error'].detail['error_code'] == 'scenario_retired', outcome['error'].detail
        with with_principal(PrincipalContext(tenant_id=c['organization_id'],user_id='test',actor_type='staff')), SessionLocal() as db:
            assert db.scalars(select(ScenarioAssignmentModel)).all() == []
            assert db.scalars(select(TaskFamilyModel)).all() == []
        assert client.get(prefix+a['organization_id']+'/scenario-options',headers=headers).json()['items'] == []
        with with_principal(principals[0]), SessionLocal() as db:
            assert db.get(TaskFamilyModel, assigned['task_family_id']).template_lifecycle_status == 'active'
    ''')
    env = {
        **os.environ, 'AIW_DATABASE_URL': runtime_role_url, 'AIW_SKIP_STARTUP_PROBE': 'false',
        'AIW_JWT_SIGNING_KEYS': '{"v1":"tenancy-test-signing-key-00000000"}',
        'AIW_PLATFORM_OPERATOR_EMAILS': '["operator@cornell.edu"]',
        'AIW_PLATFORM_OPERATOR_PASSWORD': 'operator-password-test',
        'AIW_AUTH_BOOTSTRAP_TOKEN': 'bootstrap-rls-test', 'AIW_BOOTSTRAP_AUTH_ENABLED': 'true',
        'AIW_ASSESSMENT_TOKEN_SECRET': 'a' * 64, 'AIW_MODEL_PROVIDER': 'smoke',
        'AIW_APP_BASE_URL': 'http://localhost:3024',
        'AIW_SESSION_EXECUTOR_BACKEND': 'local_subprocess',
        'PYTHONPATH': os.pathsep.join(('apps/api', 'apps/api/tests')),
    }
    result = subprocess.run([sys.executable, '-c', script], env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
