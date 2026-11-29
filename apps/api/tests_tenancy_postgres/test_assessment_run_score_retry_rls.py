"""Run-level score retry stays tenant-scoped through forced PostgreSQL RLS."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_assessment_run_score_retry_hides_cross_tenant_run_with_positive_control(
    runtime_role_url: str,
) -> None:
    tenant_home = f"tenant_run_retry_home_{uuid4().hex[:8]}"
    tenant_other = f"tenant_run_retry_other_{uuid4().hex[:8]}"
    script = textwrap.dedent(
        f"""
        from datetime import datetime, timezone
        from uuid import UUID

        from fastapi.testclient import TestClient

        from app.core.config import get_settings
        from app.core.principal_context import PrincipalContext, with_principal
        from app.core.security import UserContext
        from tests_tenancy_postgres.staff_identity import provisioned_access_token
        from app.db.router import get_session_for_tenant
        from app.main import app
        from app.models.jobs import JobRunModel
        from app.services.org_directory import ensure_organization
        from app.repositories.runtime import session_repository
        from app.services.score_submission import ensure_live_score_job_for_session
        from helpers import create_frozen_session

        home = {tenant_home!r}
        other = {tenant_other!r}
        ensure_organization(home)
        ensure_organization(other)

        def principal(tenant_id: str) -> PrincipalContext:
            return PrincipalContext(
                tenant_id=tenant_id,
                user_id=f"admin_{{tenant_id}}",
                actor_type="staff",
                roles=("admin",),
            )

        def headers(tenant_id: str) -> dict[str, str]:
            token = provisioned_access_token(
                role="admin",
                user_id=f"admin_{{tenant_id}}",
                tenant_id=tenant_id,
            ).access_token
            return {{"Authorization": f"Bearer {{token}}"}}

        with with_principal(principal(home)):
            seeded = create_frozen_session(tenant_id=home, candidate_id="seed")

        client = TestClient(app)
        run = client.post(
            "/v1/assessment-runs",
            headers=headers(home),
            json={{
                "title": "RLS run retry",
                "task_family_id": str(seeded.task_family_id),
                "policy": {{
                    "condition_assignment": "fixed",
                    "feedback_condition": "ai_feedback",
                }},
            }},
        )
        assert run.status_code == 201, run.text
        participant = client.post(
            f"/v1/assessment-runs/{{run.json()['id']}}/participants",
            headers=headers(home),
            json={{
                "participant_label": "Synthetic Candidate",
                "participant_email": "synthetic-run-retry@example.test",
            }},
        )
        assert participant.status_code == 201, participant.text
        launch = client.post(
            "/v1/assessment-launch",
            json={{"token": participant.json()["start_url"].split("token=", 1)[1]}},
        )
        assert launch.status_code == 201, launch.text
        session_id = UUID(launch.json()["session_id"])

        with with_principal(principal(home)):
            session = session_repository.get_session(session_id)
            assert session is not None
            session = session.model_copy(
                update={{
                    "status": "submitted",
                    "final_response": "Synthetic retained scoring input.",
                }}
            )
            session_repository.save_session(session)
            job = ensure_live_score_job_for_session(
                session=session,
                user=UserContext(
                    role="admin",
                    user_id=f"admin_{{home}}",
                    organization_id=home,
                    org_slug=home,
                ),
            )
            with get_session_for_tenant(home) as db:
                row = db.get(JobRunModel, str(job.job_id))
                assert row is not None
                row.status = "failed_permanent"
                row.attempt_count = 2
                row.error_code = "evaluator_schema_invalid"
                row.error_detail = "sanitized evaluator failure"
                row.completed_at = datetime.now(timezone.utc)
                row.next_attempt_at = None
                db.commit()

        hidden = client.post(
            f"/v1/assessment-runs/{{run.json()['id']}}/score-jobs/retry-failed",
            headers=headers(other),
        )
        assert hidden.status_code == 404, hidden.text
        assert hidden.json()["detail"] == "assessment run not found"

        allowed = client.post(
            f"/v1/assessment-runs/{{run.json()['id']}}/score-jobs/retry-failed",
            headers=headers(home),
        )
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["requeued"] == [
            {{"session_id": str(session_id), "job_id": str(job.job_id)}}
        ]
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
            "AIW_SESSION_EXECUTOR_BACKEND": "local_subprocess",
            "PYTHONPATH": os.pathsep.join(
                part
                for part in ("apps/api", "apps/api/tests", env.get("PYTHONPATH", ""))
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
        "assessment run score retry PostgreSQL isolation subprocess failed\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
