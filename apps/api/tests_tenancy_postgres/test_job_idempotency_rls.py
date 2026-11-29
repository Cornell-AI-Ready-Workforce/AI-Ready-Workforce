"""One job per idempotency key stays tenant-scoped under forced PostgreSQL RLS."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_same_key_in_another_tenant_creates_its_own_job_under_rls(
    runtime_role_url: str, owner_engine: Engine,
) -> None:
    tenant_a = f"tenant_job_idem_a_{uuid4().hex[:8]}"
    tenant_b = f"tenant_job_idem_b_{uuid4().hex[:8]}"
    script = textwrap.dedent(
        f"""
        from uuid import uuid4

        from sqlalchemy import select, text

        from app.core.principal_context import PrincipalContext, with_principal
        from app.core.security import UserContext
        from app.db.router import get_session_for_tenant
        from app.models.jobs import JobRunModel
        from app.services import jobs
        from app.services.org_directory import ensure_organization

        # Every submission misses the cache, so each one reaches the insert and its conflict read.
        jobs.get_cached = lambda scope, key: None

        def submit(tenant_id):
            user = UserContext(role="admin", user_id=f"{{tenant_id}}_admin",
                               organization_id=tenant_id, org_slug=tenant_id)
            principal = PrincipalContext(tenant_id=tenant_id, user_id=user.user_id,
                                         actor_type="staff", roles=("admin",))
            with with_principal(principal):
                return jobs.submit_job(
                    job_type="export", target_type="session", target_id=uuid4(), user=user,
                    request_payload={{}}, idempotency_key="shared-key",
                )

        def job_ids(tenant_id):
            principal = PrincipalContext(tenant_id=tenant_id, user_id="verify",
                                         actor_type="staff", roles=("admin",))
            with with_principal(principal), get_session_for_tenant(tenant_id) as db:
                runtime_role = db.execute(text(
                    "SELECT current_user, rolbypassrls FROM pg_roles WHERE rolname = current_user"
                )).one()
                assert runtime_role.current_user == "aiw_app_test"
                assert runtime_role.rolbypassrls is False
                return list(db.scalars(select(JobRunModel.id).where(JobRunModel.idempotency_key == "shared-key")))

        tenant_a = {tenant_a!r}
        tenant_b = {tenant_b!r}
        ensure_organization(tenant_a)
        ensure_organization(tenant_b)

        first_a = submit(tenant_a)
        assert submit(tenant_a) == first_a
        first_b = submit(tenant_b)
        assert first_b.job_id != first_a.job_id
        assert submit(tenant_b) == first_b
        assert job_ids(tenant_a) == [str(first_a.job_id)]
        assert job_ids(tenant_b) == [str(first_b.job_id)]
        """
    )
    env = os.environ.copy()
    env.update(
        {
            "AIW_DATABASE_URL": runtime_role_url,
            "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
            "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
            "AIW_MODEL_PROVIDER": "smoke",
            "AIW_LITELLM_BASE_URL": "https://litellm.local/v1",
            "AIW_LITELLM_API_KEY": "sk-tenancy-test",
            "PYTHONPATH": os.pathsep.join(
                part
                for part in ("apps/api", env.get("PYTHONPATH", ""))
                if part
            ),
        }
    )
    try:
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            cwd=os.getcwd(),
            env=env,
            check=False,
        )
    finally:
        # Later tests walk every organization; these two must not outlive this test.
        with owner_engine.begin() as conn:
            for tenant in (tenant_a, tenant_b):
                conn.execute(text("DELETE FROM job_runs WHERE tenant_id = :t"), {"t": tenant})
                conn.execute(text("DELETE FROM tenant_configs WHERE tenant_id = :t"), {"t": tenant})
                conn.execute(text("DELETE FROM organizations WHERE id = :t"), {"t": tenant})

    assert result.returncode == 0, (
        "job idempotency PostgreSQL isolation subprocess failed\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
