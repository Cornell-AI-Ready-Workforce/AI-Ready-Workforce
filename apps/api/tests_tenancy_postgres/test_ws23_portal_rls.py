import os
import subprocess
import sys
import textwrap

import pytest

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_isolated_setup_and_employee_upload_reject_without_writes(runtime_role_url):
    script = textwrap.dedent("""
        from uuid import uuid4
        from fastapi.testclient import TestClient
        from sqlalchemy import select
        from app.main import app
        from app.core.principal_context import PrincipalContext, with_principal
        from app.db.session import SessionLocal
        from app.models.identity import MembershipModel, StaffSetupTokenModel, UserModel
        from app.models.organizations import TenantConfigModel
        from app.models.assessments import EmployeeUploadBatchModel, EmployeeLinkModel, AssessmentParticipantModel
        from app.models.sessions import SessionModel
        from app.models.events import AuditLogModel, PlatformOperatorAuditLogModel

        client = TestClient(app)
        op = client.post('/v1/auth/operator-token', json={'email':'operator@cornell.edu','password':'operator-password-test'})
        assert op.status_code == 201, op.text
        headers = {'Authorization': 'Bearer '+op.json()['access_token']}
        slug = 'isolated-' + uuid4().hex[:12]
        org = client.post('/v1/operator/organizations', headers=headers,
            json={'name':slug,'slug':slug,'allowed_email_domain':'example.test'})
        assert org.status_code == 201, org.text
        tenant = org.json()['organization_id']
        path = '/v1/operator/organizations/' + tenant
        link = client.post(path+'/staff', headers=headers, json={'email':'staff@example.test','role':'org_admin'})
        assert link.status_code == 201, link.text
        principal = PrincipalContext(tenant_id=tenant,user_id='fixture',actor_type='staff')
        with with_principal(principal), SessionLocal.begin() as db:
            db.get(TenantConfigModel, tenant).isolation_tier = 'isolated_data'

        def snapshot():
            with with_principal(principal), SessionLocal() as db:
                return {model.__tablename__: db.execute(select(model.__table__).order_by(*model.__table__.primary_key.columns)).all()
                    for model in (MembershipModel, StaffSetupTokenModel, UserModel, EmployeeUploadBatchModel,
                        EmployeeLinkModel, AssessmentParticipantModel, SessionModel, AuditLogModel, PlatformOperatorAuditLogModel)}

        try:
            before = snapshot()
            setup = client.post('/v1/staff-auth/setup/complete', headers={'x-aiw-org-slug':slug},
                json={'token':link.json()['setup_url'].rsplit('/',1)[1],
                    'password':'a long password here','password_confirmation':'a long password here'})
            assert setup.status_code == 409, setup.text
            assert setup.json()['error_code'] == 'isolated_tenant_unsupported'
            assert snapshot() == before
            upload = client.post(path+'/employee-uploads', headers={**headers,'Idempotency-Key':'isolated-upload'},
                data={'scenario_id':str(uuid4())}, files={'file':('staff.csv',b'email\\nstaff@example.test\\n','text/csv')})
            assert upload.status_code == 409, upload.text
            assert upload.json()['error_code'] == 'isolated_tenant_unsupported'
            assert snapshot() == before
        finally:
            # This module shares its database with fan-out tests. Restore the
            # deliberately incomplete isolated registry fixture on every exit.
            with with_principal(principal), SessionLocal.begin() as db:
                db.get(TenantConfigModel, tenant).isolation_tier = 'shared'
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
        "PYTHONPATH": "apps/api",
    }
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr


def test_bootstrap_staff_tokens_and_audits_preserve_tenant_scope(runtime_role_url):
    script = textwrap.dedent("""
        from uuid import uuid4
        from fastapi.testclient import TestClient
        from sqlalchemy import select
        from app.main import app
        from app.core.config import get_settings
        from app.core.principal_context import PrincipalContext, with_principal
        from app.db.session import SessionLocal
        from app.models.events import AuditLogModel

        client = TestClient(app)
        user_id = 'bootstrap-user-' + uuid4().hex[:12]
        tenants, headers, cases = [], [], []
        for _ in range(2):
            tenant = 'bootstrap-' + uuid4().hex[:12]
            response = client.post('/v1/auth/token', headers={'X-Bootstrap-Token':'bootstrap-rls-test'},
                json={'tenant_id':tenant,'user_id':user_id,'role':'admin'})
            assert response.status_code == 201, response.text
            auth = {'Authorization':'Bearer '+response.json()['access_token']}
            response = client.post('/v1/cases', headers=auth,
                json={'title':'Scope','scenario':'Tenant scope','artifacts':[],'metrics':[],'allowed_tools':[]})
            assert response.status_code == 201, response.text
            tenants.append(tenant); headers.append(auth); cases.append(response.json()['id'])
        for i, tenant in enumerate(tenants):
            assert client.get('/v1/cases/'+cases[i],headers=headers[i]).status_code == 200
            assert client.get('/v1/cases/'+cases[1-i],headers=headers[i]).status_code == 404
            with with_principal(PrincipalContext(tenant_id=tenant,user_id=user_id,actor_type='staff')), SessionLocal() as db:
                entries = db.scalars(select(AuditLogModel).where(AuditLogModel.action == 'bootstrap_staff_token')).all()
                assert len(entries) == 1 and entries[0].tenant_id == tenant
        get_settings().bootstrap_auth_enabled = False
        disabled = client.post('/v1/auth/token', headers={'X-Bootstrap-Token':'bootstrap-rls-test'},
            json={'tenant_id':tenants[0],'user_id':user_id,'role':'admin'})
        assert disabled.status_code == 404 and disabled.json()['detail'] == 'Not Found'
    """)
    env = {
        **os.environ,
        "AIW_DATABASE_URL": runtime_role_url,
        "AIW_SKIP_STARTUP_PROBE": "false",
        "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
        "AIW_AUTH_BOOTSTRAP_TOKEN": "bootstrap-rls-test",
        "AIW_BOOTSTRAP_AUTH_ENABLED": "true",
        "AIW_MODEL_PROVIDER": "smoke",
        "PYTHONPATH": "apps/api",
    }
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_all_portal_paths_preserve_two_org_boundaries_and_digest_select_only(runtime_role_url):
    script = textwrap.dedent("""
        import hashlib
        from uuid import uuid4
        from fastapi.testclient import TestClient
        from sqlalchemy import select, text, update
        from sqlalchemy.exc import DBAPIError
        from app.main import app
        from app.db.session import SessionLocal
        from app.models.identity import StaffSetupTokenModel
        from app.core.principal_context import PrincipalContext, with_principal
        from app.services.tenant_export import export_tenant

        client = TestClient(app)
        op = client.post('/v1/auth/operator-token', json={'email':'operator@cornell.edu','password':'operator-password-test'})
        assert op.status_code == 201, op.text
        headers = {'Authorization': 'Bearer '+op.json()['access_token']}
        orgs = []
        links = []
        staff = []
        for prefix in ('a','b'):
            slug = prefix+uuid4().hex[:12]
            r = client.post('/v1/operator/organizations', headers=headers, json={'name':slug,'slug':slug,'allowed_email_domain':'example.test'})
            assert r.status_code == 201, r.text
            orgs.append(r.json())
            public = client.get('/v1/org-portal/public', params={'slug':slug})
            assert public.status_code == 200, public.text
            assert set(public.json()) == {'slug','name','allowed_email_domain','staff_auth_mode'}
            link = client.post('/v1/operator/organizations/'+r.json()['organization_id']+'/staff', headers=headers, json={'email':'shared@example.test','role':'org_admin'})
            assert link.status_code == 201, link.text
            links.append(link.json())

        # No tenant scope sees no setup rows. A digest grants SELECT on exactly
        # one token, and cannot update it or discover its neighbor.
        digest = hashlib.sha256(links[0]['setup_url'].rsplit('/',1)[1].encode()).hexdigest()
        with SessionLocal() as db:
            assert db.scalars(select(StaffSetupTokenModel.id)).all() == []
            db.execute(text("SELECT set_config('app.staff_setup_digest', :digest, true)"), {'digest':digest})
            rows = db.scalars(select(StaffSetupTokenModel)).all()
            assert len(rows) == 1 and rows[0].tenant_id == orgs[0]['organization_id']
            result = db.execute(update(StaffSetupTokenModel).values(revoked_at=text('now()')))
            assert result.rowcount == 0
            db.rollback()
        principal = PrincipalContext(tenant_id=orgs[0]['organization_id'],user_id='fixture',actor_type='staff')
        with with_principal(principal), SessionLocal() as db:
            assert {r.tenant_id for r in db.scalars(select(StaffSetupTokenModel))} == {orgs[0]['organization_id']}
            assert db.scalar(select(StaffSetupTokenModel).where(StaffSetupTokenModel.membership_id == links[1]['membership_id'])) is None
            try:
                db.execute(text("INSERT INTO staff_setup_tokens (id,tenant_id,membership_id,token_hash,created_by,created_by_actor_type,created_at,expires_at) VALUES (:id,:tenant,:member,:hash,'fixture','staff',now(),now()+interval '7 days')"), {'id':str(uuid4()),'tenant':orgs[1]['organization_id'],'member':links[1]['membership_id'],'hash':'f'*64})
            except DBAPIError:
                db.rollback()
            else:
                raise AssertionError('cross-tenant insertion accepted')
        for i, (org, link) in enumerate(zip(orgs, links)):
            token = link['setup_url'].rsplit('/',1)[1]
            host = {'x-aiw-org-slug':org['slug']}
            wrong = {'x-aiw-org-slug':orgs[1-i]['slug']}
            assert client.post('/v1/staff-auth/setup/inspect',headers=wrong,json={'token':token}).status_code == 404
            assert client.post('/v1/staff-auth/setup/inspect',headers=host,json={'token':token}).status_code == 200
            body = {'token':token,'password':'a long password here','password_confirmation':'a long password here'}
            assert client.post('/v1/staff-auth/setup/complete',headers=wrong,json=body).status_code == 404
            auth = client.post('/v1/staff-auth/setup/complete',headers=host,json=body)
            assert auth.status_code == 200, auth.text
            staff.append({**host,'Authorization':'Bearer '+auth.json()['access_token']})
            assert client.post('/v1/staff-auth/sign-in',headers=host,json={'email':'shared@example.test','password':'a long password here'}).status_code == 200
            assert client.get('/v1/auth/session',headers={**staff[i],**wrong}).status_code == 403
            assert client.get('/v1/auth/session',headers=staff[i]).status_code == 200
        for i, org in enumerate(orgs):
            own = org['organization_id']; foreign = links[1-i]['membership_id']
            op_path = '/v1/operator/organizations/'+own
            detail = client.get(op_path,headers=headers)
            assert detail.status_code == 200
            assert client.get('/v1/operator/organizations',headers=headers).status_code == 200
            for path in ('/v1/org-portal/staff',op_path+'/staff'):
                auth = staff[i] if path.startswith('/v1/org-portal') else headers
                listed = client.get(path,headers=auth)
                assert listed.status_code == 200, listed.text
                assert {r['membership_id'] for r in listed.json()['items']} == {links[i]['membership_id']}
                assert detail.json()['staff_count'] == len(listed.json()['items'])
                for action in ('setup-link','disable'):
                    assert client.post(path+'/'+foreign+'/'+action,headers=auth).status_code == 404
            assert client.post(op_path+'/staff',headers=staff[i],json={'email':'new@example.test','role':'org_staff'}).status_code == 403
            self_disable = client.post('/v1/org-portal/staff/'+links[i]['membership_id']+'/disable',headers=staff[i])
            assert self_disable.status_code == 409 and self_disable.json()['error_code'] == 'cannot_disable_self'
            last_admin = client.post(op_path+'/staff/'+links[i]['membership_id']+'/disable',headers=headers)
            assert last_admin.status_code == 409 and last_admin.json()['error_code'] == 'last_org_admin'
            added = client.post('/v1/org-portal/staff',headers=staff[i],json={'email':f'new{i}@example.test','role':'org_admin'})
            assert added.status_code == 201, added.text
            assert client.post('/v1/operator/organizations',headers=staff[i],json={'name':'No','slug':'no','allowed_email_domain':'example.test'}).status_code == 403
            # Organization edits are operator-only, change only the target, and keep the slug.
            for target in (op_path, '/v1/operator/organizations/'+orgs[1-i]['organization_id']):
                assert client.patch(target,headers=staff[i],json={'status':'archived'}).status_code == 403
                assert client.get(target+'/entry',headers=staff[i]).status_code == 403
            sign_in = {'email':'shared@example.test','password':'a long password here'}
            foreign_host = {'x-aiw-org-slug':orgs[1-i]['slug']}
            suspended = client.patch(op_path,headers=headers,json={'name':org['name']+' renamed','status':'suspended'})
            assert suspended.status_code == 200, suspended.text
            assert suspended.json()['slug'] == org['slug'] and suspended.json()['status'] == 'suspended'
            assert client.get('/v1/auth/session',headers=staff[i]).status_code == 401
            refused = client.post('/v1/staff-auth/sign-in',headers={'x-aiw-org-slug':org['slug']},json=sign_in)
            assert refused.status_code == 403 and refused.json()['error_code'] == 'organization_suspended'
            if i == 0:  # The first pass disables its staff member at the end of the loop.
                assert client.post('/v1/staff-auth/sign-in',headers=foreign_host,json=sign_in).status_code == 200
                assert client.get('/v1/auth/session',headers=staff[1-i]).status_code == 200
            assert client.patch(op_path,headers=headers,json={'status':'active'}).status_code == 200
            assert client.get('/v1/auth/session',headers=staff[i]).status_code == 401
            fresh = client.post('/v1/staff-auth/sign-in',headers={'x-aiw-org-slug':org['slug']},json=sign_in)
            assert fresh.status_code == 200, fresh.text
            staff[i] = {'x-aiw-org-slug':org['slug'],'Authorization':'Bearer '+fresh.json()['access_token']}
            view = op_path+'/portal-view'
            assert client.post(view,headers=headers).status_code == 200
            assert client.get(view+'/staff',headers=headers).status_code == 200
            for path, auth in (('/v1/org-portal/dashboard', staff[i]), (view+'/dashboard', headers)):
                assert client.get(path,headers=auth).status_code == 200
                assert client.get(path+'?group='+foreign,headers=auth).status_code == 404
                assert client.get(path+'?range=8',headers=auth).status_code == 422
            assert client.get(view+'/dashboard',headers=staff[i]).status_code == 403
            assert client.get('/v1/org-portal/dashboard',headers={**staff[i], 'x-aiw-org-slug':orgs[1-i]['slug']}).status_code == 403
            with with_principal(PrincipalContext(tenant_id=own,user_id='fixture',actor_type='staff')), SessionLocal.begin() as db:
                db.execute(text("UPDATE tenant_configs SET portal_features=ARRAY['team'] WHERE tenant_id=:tenant"), {'tenant':own})
            assert client.get('/v1/org-portal/dashboard',headers=staff[i]).status_code == 404
            assert client.get(view+'/dashboard',headers=headers).status_code == 404
            assert client.get(view+'/staff',headers=staff[i]).status_code == 403
            assert client.post(view+'/staff',headers=headers,json={}).status_code == 405
            assert client.delete(view,headers=headers).status_code == 204
            reset = client.post(op_path+'/staff/'+links[i]['membership_id']+'/setup-link',headers=headers)
            assert reset.status_code == 200, reset.text
            disabled = client.post(op_path+'/staff/'+links[i]['membership_id']+'/disable',headers=headers)
            assert disabled.status_code == 200, disabled.text
            assert client.get('/v1/auth/session',headers=staff[i]).status_code == 401
        exported = export_tenant(orgs[0]['organization_id'])
        assert exported['tables']['staff_setup_tokens']['count'] == 3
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
        "PYTHONPATH": "apps/api",
    }
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
