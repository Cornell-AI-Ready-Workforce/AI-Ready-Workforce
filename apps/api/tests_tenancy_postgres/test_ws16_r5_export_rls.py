"""WS16 R-5 participant and event exports stay inside the requesting tenant."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_r5_exports_exclude_cross_tenant_sessions(runtime_role_url: str) -> None:
    tenant_a = f"tenant_r5_export_a_{uuid4().hex[:8]}"
    tenant_b = f"tenant_r5_export_b_{uuid4().hex[:8]}"
    script = textwrap.dedent(
        f"""
        import csv
        import io
        from fastapi.testclient import TestClient
        from sqlalchemy import text
        from uuid import uuid4

        from app.core.principal_context import PrincipalContext, with_principal
        from tests_tenancy_postgres.staff_identity import provisioned_access_token
        from app.db.router import get_session_for_tenant
        from app.main import app
        from app.models.assessments import AssessmentParticipantModel
        from app.schemas.contracts import AssessmentRunPolicy
        from app.services.assessment_runs_lifecycle import create_assessment_run
        from app.services.org_directory import ensure_organization
        from app.repositories.runtime import session_repository
        from helpers import create_frozen_session

        tenant_a = {tenant_a!r}
        tenant_b = {tenant_b!r}
        client = TestClient(app)
        ensure_organization(tenant_a)
        ensure_organization(tenant_b)

        def headers(tenant_id: str) -> dict[str, str]:
            token = provisioned_access_token(
                role="hiring_specialist",
                user_id="r5_export_reader",
                tenant_id=tenant_id,
            ).access_token
            return {{"Authorization": f"Bearer {{token}}"}}

        def seed_run(tenant_id: str, unit: str) -> tuple[str, str]:
            with with_principal(
                PrincipalContext(
                    tenant_id=tenant_id,
                    user_id="r5_export_seed",
                    actor_type="staff",
                    roles=("admin",),
                )
            ):
                participant_id = str(uuid4())
                session = create_frozen_session(
                    tenant_id=tenant_id,
                    candidate_id="synthetic-r5-export-candidate",
                    status="active",
                    policy={{
                        "assessment_mode": "assessment",
                        "assessment_participant_id": participant_id,
                        "attempt_group_id": participant_id,
                        "attempt_index": 1,
                        "attempt_role": "single",
                        "role_context": {{"unit": unit, "role": "Analyst"}},
                    }},
                )
                run = create_assessment_run(
                    tenant_id=tenant_id,
                    title=f"{{unit}} export run",
                    status_value="active",
                    created_by="r5_export_seed",
                    task_family_id=session.task_family_id,
                    attempt_keys=None,
                    policy=AssessmentRunPolicy(
                        condition_assignment="fixed",
                        feedback_condition="ai_feedback",
                    ),
                )
                with get_session_for_tenant(tenant_id) as db:
                    db.add(
                        AssessmentParticipantModel(
                            id=participant_id,
                            organization_id=tenant_id,
                            run_id=str(run.id),
                            task_family_id=str(session.task_family_id),
                            is_preview=False,
                            session_id=str(session.id),
                            participant_label="Synthetic export participant",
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
                session_repository.append_events(
                    session.id,
                    [{{"event_type": "assistant_message", "payload": {{
                        "message": f"private {{unit}} content"
                    }}}}],
                    producer="assistant",
                )
                return str(run.id), str(session.id)

        tenant_a_run, tenant_a_session = seed_run(tenant_a, "Tenant A unit")
        tenant_b_run, tenant_b_session = seed_run(tenant_b, "Tenant B secret unit")

        participants = client.get(
            f"/v1/assessment-runs/{{tenant_a_run}}/export.csv",
            headers=headers(tenant_a),
        )
        events = client.get(
            f"/v1/assessment-runs/{{tenant_a_run}}/events.csv",
            headers=headers(tenant_a),
        )

        assert participants.status_code == 200, participants.text
        participant_rows = list(csv.DictReader(io.StringIO(participants.text)))
        assert len(participant_rows) == 1
        assert participant_rows[0]["session_id"] == tenant_a_session
        assert participant_rows[0]["function"] == "Tenant A unit"
        assert tenant_b_session not in participants.text
        assert "Tenant B secret unit" not in participants.text

        assert events.status_code == 200, events.text
        event_rows = list(csv.DictReader(io.StringIO(events.text)))
        assert event_rows
        assert {{row["session_id"] for row in event_rows}} == {{tenant_a_session}}
        assert tenant_b_session not in events.text
        assert "private Tenant A unit content" not in events.text
        assert "private Tenant B secret unit content" not in events.text

        assert client.get(
            f"/v1/assessment-runs/{{tenant_b_run}}/export.csv",
            headers=headers(tenant_a),
        ).status_code == 404
        assert client.get(
            f"/v1/assessment-runs/{{tenant_b_run}}/events.csv",
            headers=headers(tenant_a),
        ).status_code == 404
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
        "R-5 export HTTP PostgreSQL isolation subprocess failed\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
