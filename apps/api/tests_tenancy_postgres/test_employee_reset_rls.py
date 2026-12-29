import os
import subprocess
import sys
import textwrap

import pytest

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_foreign_employee_reset_has_same_refusal_as_absent_employee(runtime_role_url):
    script = textwrap.dedent("""
        from uuid import uuid4
        from fastapi.testclient import TestClient
        from sqlalchemy import select

        from app.core.principal_context import PrincipalContext, with_principal
        from app.db.session import SessionLocal
        from app.main import app
        from app.models.assessments import AssessmentParticipantModel
        from app.models.events import AuditLogModel
        from employee_reset_fixture import invite_pair
        from test_ws23_organizations import create_org
        from test_ws23_staff_auth import add_staff, bearer, complete

        client = TestClient(app)
        auth = client.post('/v1/auth/operator-token', json={'email':'operator@cornell.edu','password':'operator-password-test'})
        headers = {'Authorization': 'Bearer ' + auth.json()['access_token']}
        a, b = [create_org(client, headers, slug='reset-' + uuid4().hex[:12]) for _ in range(2)]
        invite_pair(client, headers, a)
        def admin(org):
            link = add_staff(client, headers, org, email=org['slug']+'@acme.example')
            return bearer(complete(client, link, org['slug']), org['slug'])
        owner, other = admin(a), admin(b)
        def snapshot():
            principal = PrincipalContext(tenant_id=a['organization_id'], user_id='fixture', actor_type='staff')
            with with_principal(principal), SessionLocal() as db:
                return [db.execute(select(m.__table__).order_by(m.id)).all()
                        for m in (AssessmentParticipantModel, AuditLogModel)]
        before = snapshot()
        assert len(before[0]) == 2
        path = '/v1/org-portal/employee-reset'
        for dry_run in (True, False):
            for email in ('private@acme.example', 'absent@acme.example'):
                denied = client.post(path, headers={**other, 'x-aiw-tenant-id':a['organization_id']},
                                     json={'email':email, 'dry_run':dry_run})
                assert denied.status_code == 404 and denied.json()['error_code'] == 'employee_task_not_found', denied.text
        assert before == snapshot()
        ok = client.post(path, headers=owner, json={'email':'private@acme.example', 'dry_run':False})
        assert ok.status_code == 200, ok.text
        assert len(snapshot()[1]) == len(before[1]) + 1
    """)
    env = {
        **os.environ, "AIW_DATABASE_URL": runtime_role_url, "AIW_SKIP_STARTUP_PROBE": "false",
        "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
        "AIW_PLATFORM_OPERATOR_EMAILS": '["operator@cornell.edu"]',
        "AIW_PLATFORM_OPERATOR_PASSWORD": "operator-password-test",
        "AIW_ASSESSMENT_TOKEN_SECRET": "a" * 64, "AIW_MODEL_PROVIDER": "smoke",
        "AIW_APP_BASE_URL": "http://localhost:3024",
        "PYTHONPATH": os.pathsep.join(("apps/api", "apps/api/tests")),
    }
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
