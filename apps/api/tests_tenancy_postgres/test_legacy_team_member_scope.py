"""The legacy member update takes its tenant from the bearer, never from the path or a header."""
import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest
from sqlalchemy import text

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def _drop_tenants(owner_engine, tenants):
    with owner_engine.begin() as conn:
        for tenant in tenants:
            conn.execute(text("SELECT set_config('app.current_tenant_id', :v, true)"), {"v": tenant})
            for table in ("staff_setup_tokens", "audit_logs", "memberships"):
                conn.execute(text(f"DELETE FROM {table} WHERE tenant_id = :t"), {"t": tenant})
            conn.execute(text("DELETE FROM users WHERE id IN (:a, :s)"), {"a": "admin_" + tenant, "s": "staff_" + tenant})
            for table in ("tenant_public_profiles", "tenant_configs"):
                conn.execute(text(f"DELETE FROM {table} WHERE tenant_id = :t"), {"t": tenant})
            conn.execute(text("DELETE FROM organizations WHERE id = :t"), {"t": tenant})


def test_legacy_member_update_cannot_reach_another_tenant(migrated_database_url, runtime_role_url, owner_engine):
    suffix = uuid4().hex[:8]
    tenants = ["legacy_a_" + suffix, "legacy_b_" + suffix]
    script = textwrap.dedent('''
        import os
        from datetime import datetime, timedelta, timezone
        from fastapi.testclient import TestClient
        from app.core.principal_context import PrincipalContext, with_principal
        from app.core.security import issue_access_token
        from app.db.session import SessionLocal
        from app.main import app
        from app.models.identity import MembershipModel, StaffSetupTokenModel
        from app.services.org_directory import ensure_membership, ensure_organization, ensure_user

        a, b = os.environ["TENANT_A"], os.environ["TENANT_B"]
        members = {}
        for tenant in (a, b):
            ensure_organization(tenant, slug=tenant.replace("_", "-"))
            ensure_user("admin_" + tenant, email="admin_" + tenant + "@fixtures.test")
            members[tenant] = ensure_membership(organization_id=tenant, user_id="admin_" + tenant, role="admin")["id"]
        token = issue_access_token(role="admin", user_id="admin_" + a, tenant_id=a).access_token
        client = TestClient(app)
        path = "/v1/team/members/" + members[b]
        own_host = client.patch(path, headers={"Authorization": "Bearer " + token, "X-AIW-Org-Slug": a.replace("_", "-")},
                                json={"is_active": False, "role": "developer"})
        assert own_host.status_code == 404, own_host.text
        other_host = client.patch(path, headers={"Authorization": "Bearer " + token, "X-AIW-Org-Slug": b.replace("_", "-")},
                                  json={"is_active": False})
        assert other_host.status_code == 403, other_host.text
        with SessionLocal() as db:
            member = db.get(MembershipModel, members[b])
            assert (member.role, member.is_active, member.auth_version) == ("admin", True, 0)

        # Same tenant: the disable revokes an open setup link under forced RLS.
        staff = "staff_" + a
        ensure_user(staff, email=staff + "@fixtures.test")
        now = datetime.now(timezone.utc)
        with with_principal(PrincipalContext(tenant_id=a, user_id="fixture", actor_type="staff")), SessionLocal.begin() as db:
            db.add(MembershipModel(id=staff, user_id=staff, organization_id=a, role="org_staff", is_active=True))
            db.flush()
            db.add(StaffSetupTokenModel(id=staff, tenant_id=a, membership_id=staff, token_hash=staff.ljust(64, "0"),
                                        created_by="fixture", created_by_actor_type="operator",
                                        created_at=now, expires_at=now + timedelta(days=7)))
        disabled = client.patch("/v1/team/members/" + staff, json={"is_active": False},
                                headers={"Authorization": "Bearer " + token, "X-AIW-Org-Slug": a.replace("_", "-")})
        assert disabled.status_code == 200, disabled.text
        with with_principal(PrincipalContext(tenant_id=a, user_id="fixture", actor_type="staff")), SessionLocal() as db:
            assert db.get(StaffSetupTokenModel, staff).revoked_at is not None
            assert db.get(MembershipModel, staff).auth_version == 1
    ''')
    env = {**os.environ,
           "TENANT_A": tenants[0],
           "TENANT_B": tenants[1],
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
        _drop_tenants(owner_engine, tenants)
    assert result.returncode == 0, result.stdout + result.stderr[-3000:]
