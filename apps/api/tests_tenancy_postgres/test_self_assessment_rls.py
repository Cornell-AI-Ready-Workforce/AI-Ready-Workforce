"""Self-assessment access stays candidate- and tenant-scoped under Postgres RLS."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


@pytest.mark.parametrize("feedback_condition", ["self_reflection", "ai_feedback"])
def test_self_assessment_is_candidate_and_tenant_scoped(
    migrated_database_url: str,
    runtime_role_url: str,
    feedback_condition: str,
) -> None:
    tenant_home_id = f"tenant_reflect_{uuid4().hex[:8]}"
    tenant_other_id = f"tenant_intrude_{uuid4().hex[:8]}"
    script = textwrap.dedent(
        f"""
        from uuid import UUID

        from fastapi.testclient import TestClient

        from app.core.config import get_settings
        from app.core.principal_context import PrincipalContext, with_principal
        from tests_tenancy_postgres.staff_identity import provisioned_access_token
        from app.main import app
        from app.services.org_directory import ensure_organization
        from app.repositories.runtime import session_repository
        from app.repositories.session_reads import get_candidate_assessment
        from helpers import create_two_attempt_candidate_workspace_family

        client = TestClient(app)

        def staff_headers(tenant_id: str) -> dict[str, str]:
            token = provisioned_access_token(
                role="admin",
                user_id=f"reflect_admin_{{tenant_id}}",
                tenant_id=tenant_id,
            ).access_token
            return {{"Authorization": f"Bearer {{token}}"}}

        home = {tenant_home_id!r}
        other = {tenant_other_id!r}
        ensure_organization(home)
        ensure_organization(other)
        with with_principal(
            PrincipalContext(
                tenant_id=home,
                user_id=f"reflect_admin_{{home}}",
                actor_type="staff",
                roles=("admin",),
            )
        ):
            family = create_two_attempt_candidate_workspace_family(tenant_id=home)
        run = client.post(
            "/v1/assessment-runs",
            headers=staff_headers(home),
            json={{
                "title": "RLS reflection regression",
                "task_family_id": str(family.id),
                "policy": {{
                    "condition_assignment": "fixed",
                    "feedback_condition": {feedback_condition!r},
                    "improvement_bonus": True,
                }},
            }},
        )
        assert run.status_code == 201, run.text
        participant = client.post(
            f"/v1/assessment-runs/{{run.json()['id']}}/participants",
            headers=staff_headers(home),
            json={{
                "participant_label": "Reflection RLS Candidate",
                "participant_email": "reflection-rls@example.test",
            }},
        )
        assert participant.status_code == 201, participant.text
        launch = client.post(
            "/v1/assessment-launch",
            json={{
                "token": participant.json()["start_url"].split("token=", 1)[1]
            }},
        )
        assert launch.status_code == 201, launch.text
        session_id = launch.json()["session_id"]
        with with_principal(
            PrincipalContext(
                tenant_id=home,
                user_id=launch.json()["candidate_id"],
                actor_type="candidate_session",
                roles=("candidate",),
            )
        ):
            session = session_repository.get_session(UUID(session_id))
            assert session is not None
            own = get_candidate_assessment(UUID(session_id), tenant_id=home, candidate_id=launch.json()["candidate_id"])
            assert own is not None and own[1] == session
            session_repository.save_session(
                session.model_copy(update={{"status": "submitted"}})
            )
        # The repository receives both valid lookup keys, but the current principal belongs to another tenant.
        with with_principal(PrincipalContext(
            tenant_id=other, user_id=launch.json()["candidate_id"], actor_type="candidate_session", roles=("candidate",),
        )):
            assert get_candidate_assessment(
                UUID(session_id), tenant_id=home, candidate_id=launch.json()["candidate_id"],
            ) is None
        owning_headers = {{
            "Authorization": f"Bearer {{launch.json()['access_token']}}"
        }}
        owning_response = client.get(
            f"/v1/assessment-sessions/{{session_id}}/self-assessment",
            headers=owning_headers,
        )
        assert owning_response.status_code == 200, owning_response.text
        answers = {{"rating": 4, "comment": "synthetic-comment"}}
        saved = client.post(
            f"/v1/assessment-sessions/{{session_id}}/self-assessment",
            headers=owning_headers, json=answers,
        )
        assert saved.status_code == 201, saved.text
        assert saved.json()["recorded"]["rating"] == 4

        for tenant_id, user_id in (
            (home, "wrong-candidate"),
            (other, launch.json()["candidate_id"]),
        ):
            token = provisioned_access_token(
                role="candidate",
                user_id=user_id,
                tenant_id=tenant_id,
            ).access_token
            headers = {{"Authorization": f"Bearer {{token}}"}}
            get_response = client.get(
                f"/v1/assessment-sessions/{{session_id}}/self-assessment",
                headers=headers,
            )
            post_response = client.post(
                f"/v1/assessment-sessions/{{session_id}}/self-assessment",
                headers=headers,
                json=answers,
            )
            assert get_response.status_code == 404, get_response.text
            assert post_response.status_code == 404, post_response.text
        """
    )
    env = os.environ.copy()
    env.update(
        {
            "AIW_DATABASE_URL": runtime_role_url,
            "AIW_DATABASE_OWNER_URL": migrated_database_url,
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
        f"self-assessment subprocess failed\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
