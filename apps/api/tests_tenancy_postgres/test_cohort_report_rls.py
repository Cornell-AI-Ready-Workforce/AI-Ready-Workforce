"""WS16 R-3 cohort aggregation stays tenant-scoped through HTTP and RLS."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_cohort_report_http_endpoint_excludes_cross_tenant_sessions_and_participants(
    runtime_role_url: str,
) -> None:
    tenant_a = f"tenant_cohort_a_{uuid4().hex[:8]}"
    tenant_b = f"tenant_cohort_b_{uuid4().hex[:8]}"
    script = textwrap.dedent(
        f"""
        from fastapi.testclient import TestClient
        from sqlalchemy import text
        from uuid import uuid4

        from app.core.principal_context import PrincipalContext, with_principal
        from tests_tenancy_postgres.staff_identity import provisioned_access_token
        from app.db.router import get_session_for_tenant
        from app.main import app
        from app.models.assessments import (
            AssessmentParticipantModel,
            AssessmentRunModel,
        )
        from app.models.sessions import (
            SessionModel,
        )
        from app.services.org_directory import ensure_organization
        from helpers import create_frozen_session, persist_scored_result, steps_score

        tenant_a = {tenant_a!r}
        tenant_b = {tenant_b!r}
        client = TestClient(app)
        ensure_organization(tenant_a)
        ensure_organization(tenant_b)

        def headers(tenant_id: str) -> dict[str, str]:
            token = provisioned_access_token(
                role="hiring_specialist",
                user_id="cohort_reader",
                tenant_id=tenant_id,
            ).access_token
            return {{"Authorization": f"Bearer {{token}}"}}

        def seed_scored_session(tenant_id: str, unit: str) -> str:
            with with_principal(
                PrincipalContext(
                    tenant_id=tenant_id,
                    user_id="cohort_seed",
                    actor_type="staff",
                    roles=("admin",),
                )
            ):
                participant_id = str(uuid4())
                session = create_frozen_session(
                    tenant_id=tenant_id,
                    candidate_id="synthetic-cohort-candidate",
                    status="scored",
                    policy={{
                        "assessment_mode": "assessment",
                        "assessment_participant_id": participant_id,
                        "attempt_group_id": participant_id,
                        "attempt_index": 1,
                        "attempt_role": "single",
                        "role_context": {{"unit": unit, "role": "Analyst"}},
                    }},
                )
                persist_scored_result(
                    session.id,
                    steps_score(session.id),
                    tenant_id=tenant_id,
                )
                with get_session_for_tenant(tenant_id) as db:
                    db.add(
                        AssessmentParticipantModel(
                            id=participant_id,
                            organization_id=tenant_id,
                            run_id=None,
                            task_family_id=str(session.task_family_id),
                            is_preview=False,
                            session_id=str(session.id),
                            participant_label="Synthetic cohort participant",
                            participant_email=(
                                f"synthetic-{{participant_id}}@example.test"
                            ),
                            launch_token_hash=uuid4().hex + uuid4().hex,
                            launch_metadata={{}},
                            attempt_group_id=participant_id,
                            attempt_index=1,
                            attempt_role="single",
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
                return str(session.id)

        tenant_a_session = seed_scored_session(tenant_a, "Tenant A unit")
        tenant_b_session = seed_scored_session(tenant_b, "Tenant B secret unit")

        response = client.get(
            "/v1/analytics/cohort-report",
            headers=headers(tenant_a),
        )

        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["funnel"] == {{
            "invited": 1,
            "started": 1,
            "submitted": 1,
            "scored": 1,
        }}
        assert payload["by_unit"] == [{{
            "key": "Tenant A unit",
            "suppressed": True,
        }}]
        serialized = response.text
        assert tenant_a_session not in serialized
        assert tenant_b_session not in serialized
        assert "Tenant B secret unit" not in serialized
        assert "adaptive_feedback_pair" not in serialized

        with with_principal(
            PrincipalContext(
                tenant_id=tenant_b,
                user_id="cohort_seed",
                actor_type="staff",
                roles=("admin",),
            )
        ):
            with get_session_for_tenant(tenant_b) as db:
                tenant_b_run = str(uuid4())
                db.add(
                    AssessmentRunModel(
                        id=tenant_b_run,
                        organization_id=tenant_b,
                        task_family_id=db.get(SessionModel, tenant_b_session).task_family_id,
                        attempt_keys=["attempt_1"],
                        policy={{}},
                        title="Tenant B run",
                        status="active",
                    )
                )
                db.commit()
        foreign_run = client.get(
            f"/v1/analytics/cohort-report?run_id={{tenant_b_run}}",
            headers=headers(tenant_a),
        )
        assert foreign_run.status_code == 404, foreign_run.text
        assert "Tenant B" not in foreign_run.text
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
                for part in (
                    "apps/api",
                    "apps/api/tests",
                    env.get("PYTHONPATH", ""),
                )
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
        "cohort report HTTP PostgreSQL isolation subprocess failed\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
