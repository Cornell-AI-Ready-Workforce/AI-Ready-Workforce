"""The locked tenant settings save and profile backfill under the runtime role: own row only."""
import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest
from sqlalchemy import text

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_settings_save_locks_and_writes_only_the_principal_tenant_row(migrated_database_url, runtime_role_url, owner_engine):
    tenant, other = ("tenant_config_rls_" + uuid4().hex[:8] for _ in range(2))
    script = textwrap.dedent('''
        import os
        from app.core.principal_context import PrincipalContext, with_principal
        from app.core.security import UserContext
        from app.db.tenant_config import TenantConfigMissingError
        from app.schemas.tenancy import TenantConfigUpdateRequest
        from app.services.org_directory import ensure_organization
        from app.services.tenant_config import get_public_profile, update_tenant_config

        tenant, other = os.environ["TENANT"], os.environ["OTHER"]
        ensure_organization(tenant)
        ensure_organization(other)
        principal = PrincipalContext(tenant_id=tenant, user_id="admin_rls", actor_type="staff", roles=("admin",))
        with with_principal(principal):
            saved = update_tenant_config(
                UserContext(role="admin", user_id="admin_rls", organization_id=tenant, org_slug=tenant),
                TenantConfigUpdateRequest(data_residency="eu", branding={"display_name": "Tenant RLS"}),
            )
            assert saved.config_version == 2
            try:
                update_tenant_config(
                    UserContext(role="admin", user_id="admin_rls", organization_id=other, org_slug=other),
                    TenantConfigUpdateRequest(data_residency="eu"),
                )
            except TenantConfigMissingError:
                pass
            else:
                raise AssertionError("a save for another tenant found its row")
            try:
                get_public_profile(other)
            except TenantConfigMissingError:
                pass
            else:
                raise AssertionError("a profile backfill for another tenant locked its row")
        with with_principal(PrincipalContext(tenant_id=other, user_id="admin_rls", actor_type="staff", roles=("admin",))):
            assert get_public_profile(other).tenant_id == other
    ''')
    env = {**os.environ,
           "TENANT": tenant,
           "OTHER": other,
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
        assert result.returncode == 0, result.stdout + result.stderr[-3000:]
        with owner_engine.connect() as conn:
            rows = dict(conn.execute(
                text("SELECT tenant_id, data_residency || ':' || config_version FROM tenant_configs WHERE tenant_id IN (:a, :b)"),
                {"a": tenant, "b": other},
            ).all())
            profiles = dict(conn.execute(
                text("SELECT tenant_id, display_name FROM tenant_public_profiles WHERE tenant_id IN (:a, :b)"),
                {"a": tenant, "b": other},
            ).all())
        assert rows == {tenant: "eu:2", other: "us:1"}
        assert profiles[tenant] == "Tenant RLS"
        assert other in profiles
    finally:
        with owner_engine.begin() as conn:
            for tenant_id in (tenant, other):
                conn.execute(text("SELECT set_config('app.current_tenant_id', :v, true)"), {"v": tenant_id})
                for table in ("audit_logs", "tenant_public_profiles", "tenant_configs"):
                    conn.execute(text(f"DELETE FROM {table} WHERE tenant_id = :t"), {"t": tenant_id})
                conn.execute(text("DELETE FROM organizations WHERE id = :t"), {"t": tenant_id})
