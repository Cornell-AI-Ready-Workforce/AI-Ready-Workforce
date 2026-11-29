"""Dev login-as reads forced-RLS tenant config only for the requested org."""
import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_dev_login_as_under_runtime_role(migrated_database_url, runtime_role_url):
    script = textwrap.dedent('''
        import os
        from fastapi.testclient import TestClient
        from app.main import app
        from app.services.org_directory import ensure_membership, ensure_organization, ensure_user

        client = TestClient(app)
        suffix = os.environ["DEV_LOGIN_TEST_SUFFIX"]
        orgs = [("devlogin_a_" + suffix, "devlogin-a-" + suffix), ("devlogin_b_" + suffix, "devlogin-b-" + suffix)]
        for tenant, slug in orgs:
            ensure_organization(tenant, slug=slug)
            ensure_user("admin_" + tenant, email="admin_" + tenant + "@fixtures.test")
            ensure_membership(organization_id=tenant, user_id="admin_" + tenant, role="admin")

        def login_as(slug, user_id):
            return client.post("/v1/dev/login-as", headers={"X-Bootstrap-Token": "dev-login-rls-test"},
                               json={"org_slug": slug, "user_id": user_id})

        for tenant, slug in orgs:
            response = login_as(slug, "admin_" + tenant)
            assert response.status_code == 200, response.text
            session = response.json()["session"]
            assert session["organization_id"] == tenant
            assert session["org_slug"] == slug
            assert session["portal_features"]
        # A member of B never gets a session on A's host.
        assert login_as(orgs[0][1], "admin_" + orgs[1][0]).status_code == 403
    ''')
    env = {**os.environ,
           "DEV_LOGIN_TEST_SUFFIX": uuid4().hex[:8],
           "AIW_DATABASE_URL": runtime_role_url,
           "AIW_DATABASE_OWNER_URL": migrated_database_url,
           "AIW_AUTH_BOOTSTRAP_TOKEN": "dev-login-rls-test",
           "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
           "AIW_MODEL_PROVIDER": "smoke",
           "AIW_LITELLM_BASE_URL": "https://litellm.local/v1",
           "AIW_LITELLM_API_KEY": "sk-tenancy-test",
           "AIW_SESSION_EXECUTOR_BACKEND": "local_subprocess",
           "PYTHONPATH": os.pathsep.join(["apps/api", "apps/api/tests", os.environ.get("PYTHONPATH", "")])}
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
