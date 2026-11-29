"""Feedback reaction (WS19 P-3) must stay tenant-scoped under real Postgres RLS."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_feedback_reaction_is_tenant_scoped(
    migrated_database_url: str,
    runtime_role_url: str,
) -> None:
    """A candidate token from another tenant cannot reach a session's
    reaction endpoint, and the recorded event stays in its own tenant."""

    tenant_home_id = f"tenant_react_{uuid4().hex[:8]}"
    tenant_other_id = f"tenant_intrude_{uuid4().hex[:8]}"
    script = textwrap.dedent(
        f"""
        import hashlib
        from uuid import UUID, uuid4
        from fastapi.testclient import TestClient

        from app.core.config import get_settings
        from app.core.principal_context import PrincipalContext, with_principal
        from tests_tenancy_postgres.staff_identity import provisioned_access_token
        from app.main import app
        from app.services.org_directory import ensure_organization
        from helpers import create_candidate_workspace_family

        client = TestClient(app)
        settings = get_settings()

        def staff_headers(tenant_id: str) -> dict[str, str]:
            token = provisioned_access_token(
                role="admin",
                user_id=f"react_admin_{{tenant_id}}",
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
                user_id=f"react_admin_{{home}}",
                actor_type="staff",
                roles=("admin",),
            )
        ):
            family = create_candidate_workspace_family(tenant_id=home)
        run = client.post(
            "/v1/assessment-runs",
            headers=staff_headers(home),
            json={{
                "title": "RLS reaction regression",
                "task_family_id": str(family.id),
                "policy": {{
                    "condition_assignment": "fixed",
                    "feedback_condition": "ai_feedback",
                }},
            }},
        )
        assert run.status_code == 201, run.text
        participant = client.post(
            f"/v1/assessment-runs/{{run.json()['id']}}/participants",
            headers=staff_headers(home),
            json={{
                "participant_label": "Reaction RLS Candidate",
                "participant_email": "reaction-rls@example.test",
            }},
        )
        assert participant.status_code == 201, participant.text
        token = participant.json()["start_url"].split("token=", 1)[1]
        launch = client.post("/v1/assessment-launch", json={{"token": token}})
        assert launch.status_code == 201, launch.text
        session_id = launch.json()["session_id"]

        from app.repositories.runtime import session_repository
        from app.services.feedback_instances import first_served_feedback
        from app.repositories.feedback_content import retain_feedback_content
        from app.services.raw_content_retention import read_feedback_content
        instance_id = str(uuid4())
        retained_text = "Only the home tenant may read this feedback."
        with with_principal(PrincipalContext(tenant_id=home, user_id="admin", actor_type="staff", roles=("admin",))):
            session_repository.append_events(UUID(session_id), [{{
                "event_type": "feedback_instance_served",
                "payload": {{"instance_id": instance_id, "content_sha256": hashlib.sha256(retained_text.encode()).hexdigest()}},
            }}], producer="session_lifecycle", on_insert=lambda db: retain_feedback_content(
                db, tenant_id=home, session_id=session_id, instance_id=instance_id, content={{"text": retained_text, "debrief": {{"scoring_protocol": "steps_v1"}}}}))
            assert first_served_feedback(tenant_id=home, session_id=UUID(session_id))[1]["text"] == retained_text

        # A candidate principal from the other tenant cannot even observe the
        # session: 404, not 409, so existence never leaks across tenants.
        intruder = provisioned_access_token(
            role="candidate",
            user_id=launch.json()["candidate_id"],
            tenant_id=other,
        ).access_token
        cross = client.post(
            f"/v1/assessment-sessions/{{session_id}}/feedback-reaction",
            headers={{"Authorization": f"Bearer {{intruder}}"}},
            json={{"usefulness": "very"}},
        )
        assert cross.status_code == 404, cross.text
        displayed = client.post(
            f"/v1/sessions/{{session_id}}/feedback-instance/{{instance_id}}/displayed",
            headers={{"Authorization": f"Bearer {{intruder}}"}}, json={{"outcome": "displayed"}},
        )
        assert displayed.status_code == 404, displayed.text
        debrief = client.get(f"/v1/assessment-sessions/{{session_id}}/debrief", headers={{"Authorization": f"Bearer {{intruder}}"}})
        assert debrief.status_code == 404, debrief.text
        with with_principal(PrincipalContext(tenant_id=other, user_id="intruder", actor_type="candidate_session", roles=("candidate",))):
            assert first_served_feedback(tenant_id=other, session_id=UUID(session_id)) is None
            assert read_feedback_content(tenant_id=other, session_id=session_id, instance_id=instance_id) is None
            from app.db.router import get_session_for_tenant
            from app.models.sessions import SessionModel
            with get_session_for_tenant(other) as db:
                assert db.get(SessionModel, session_id) is None
            assert session_repository.list_events(UUID(session_id)) == []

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
        "feedback reaction subprocess failed\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
