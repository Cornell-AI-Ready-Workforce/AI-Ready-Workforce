"""SSO auto-provision under the runtime role: lock, lookup, insert, and the disabled-member and disabled-user refusals."""
import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest
from sqlalchemy import text

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_provision_membership_under_runtime_role(migrated_database_url, runtime_role_url, owner_engine):
    tenant = "sso_provision_" + uuid4().hex[:8]
    script = textwrap.dedent('''
        import os
        from app.core.principal_context import PrincipalContext, with_principal
        from app.db.session import SessionLocal
        from app.models.identity import MembershipModel, UserModel
        from app.services.org_directory import ensure_organization, ensure_user
        from app.services.sso.errors import SSOError
        from app.services.sso.provisioning import provision_membership, require_active_user

        tenant = os.environ["TENANT"]
        ensure_organization(tenant)
        principal = PrincipalContext(tenant_id=tenant, user_id="sso-provisioner", actor_type="staff", roles=("admin",))
        with with_principal(principal):
            def provision(user_id):
                return provision_membership(organization_id=tenant, user_id=user_id, email=user_id + "@fixtures.test",
                                            display_name=user_id, role="hiring_specialist", issuer="https://idp.test")
            first = provision("new_" + tenant)
            assert provision("new_" + tenant) == first
            with SessionLocal.begin() as db:
                db.get(MembershipModel, first["id"]).is_active = False
            assert provision("new_" + tenant) is None
            ensure_user("off_" + tenant, email="off_" + tenant + "@fixtures.test", is_active=False)
            assert provision("off_" + tenant) is None
            with SessionLocal() as db:
                assert db.get(UserModel, "off_" + tenant).is_active is False
            require_active_user("new_" + tenant)
            try:
                require_active_user("off_" + tenant)
            except SSOError:
                pass
            else:
                raise AssertionError("a globally disabled user passed require_active_user")
    ''')
    env = {**os.environ,
           "TENANT": tenant,
           "AIW_DATABASE_URL": runtime_role_url,
           "AIW_DATABASE_OWNER_URL": migrated_database_url,
           "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
           "AIW_MODEL_PROVIDER": "smoke",
           "AIW_LITELLM_BASE_URL": "https://litellm.local/v1",
           "AIW_LITELLM_API_KEY": "sk-tenancy-test",
           "AIW_SESSION_EXECUTOR_BACKEND": "local_subprocess",
           "PYTHONPATH": os.pathsep.join(["apps/api", "apps/api/tests", os.environ.get("PYTHONPATH", "")])}
    try:
        result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=90)
    finally:
        with owner_engine.begin() as conn:
            conn.execute(text("SELECT set_config('app.current_tenant_id', :v, true)"), {"v": tenant})
            for table in ("audit_logs", "memberships"):
                conn.execute(text(f"DELETE FROM {table} WHERE tenant_id = :t"), {"t": tenant})
            for user_id in ("new_" + tenant, "off_" + tenant):
                conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": user_id})
            for table in ("tenant_public_profiles", "tenant_configs"):
                conn.execute(text(f"DELETE FROM {table} WHERE tenant_id = :t"), {"t": tenant})
            conn.execute(text("DELETE FROM organizations WHERE id = :t"), {"t": tenant})
    assert result.returncode == 0, result.stdout + result.stderr[-3000:]
