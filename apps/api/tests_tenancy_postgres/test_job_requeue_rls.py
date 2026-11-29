"""Job requeue stays tenant-scoped through HTTP and forced PostgreSQL RLS."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_job_requeue_endpoint_hides_cross_tenant_job_under_rls(
    runtime_role_url: str,
) -> None:
    tenant_a = f"tenant_job_requeue_a_{uuid4().hex[:8]}"
    tenant_b = f"tenant_job_requeue_b_{uuid4().hex[:8]}"
    script = textwrap.dedent(
        f"""
        from datetime import datetime, timezone
        from uuid import uuid4

        from fastapi.testclient import TestClient
        from sqlalchemy import text

        from app.core.principal_context import PrincipalContext, with_principal
        from tests_tenancy_postgres.staff_identity import provisioned_access_token
        from app.db.router import get_session_for_tenant
        from app.main import app
        from app.models.jobs import JobRunModel
        from app.services.org_directory import ensure_organization

        tenant_a = {tenant_a!r}
        tenant_b = {tenant_b!r}
        ensure_organization(tenant_a)
        ensure_organization(tenant_b)
        job_id = str(uuid4())
        now = datetime.now(timezone.utc)

        with with_principal(
            PrincipalContext(
                tenant_id=tenant_a,
                user_id="job_requeue_seed",
                actor_type="staff",
                roles=("admin",),
            )
        ):
            with get_session_for_tenant(tenant_a) as db:
                db.add(
                    JobRunModel(
                        id=job_id,
                        tenant_id=tenant_a,
                        created_by="tenant_a_staff",
                        job_type="export",
                        target_type="session",
                        target_id=str(uuid4()),
                        status="failed_permanent",
                        request_payload={{}},
                        result_payload=None,
                        error_code="validation_error",
                        error_detail="sanitized failure",
                        attempt_count=1,
                        max_attempts=3,
                        created_at=now,
                        updated_at=now,
                        completed_at=now,
                    )
                )
                db.commit()
                runtime_role = db.execute(
                    text(
                        "SELECT current_user, rolbypassrls "
                        "FROM pg_roles WHERE rolname = current_user"
                    )
                ).one()
        assert runtime_role.current_user == "aiw_app_test"
        assert runtime_role.rolbypassrls is False

        token = provisioned_access_token(
            role="hiring_specialist",
            user_id="tenant_b_job_reader",
            tenant_id=tenant_b,
        ).access_token
        response = TestClient(app).post(
            f"/v1/jobs/{{job_id}}/requeue",
            headers={{"Authorization": f"Bearer {{token}}"}},
        )
        assert response.status_code == 404, response.text
        assert response.json()["detail"] == "Job not found"

        with with_principal(
            PrincipalContext(
                tenant_id=tenant_a,
                user_id="job_requeue_verify",
                actor_type="staff",
                roles=("admin",),
            )
        ):
            with get_session_for_tenant(tenant_a) as db:
                unchanged = db.get(JobRunModel, job_id)
                assert unchanged is not None
                assert unchanged.status == "failed_permanent"
                assert unchanged.attempt_count == 1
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
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=os.getcwd(),
        env=env,
        check=False,
    )

    assert result.returncode == 0, (
        "job requeue endpoint PostgreSQL isolation subprocess failed\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
