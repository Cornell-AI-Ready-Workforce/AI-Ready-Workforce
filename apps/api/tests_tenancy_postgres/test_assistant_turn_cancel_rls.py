"""Assistant-turn settlement stays invisible across tenant principals."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


@pytest.mark.parametrize("action", ["cancel", "expire"])
def test_assistant_turn_settlement_is_cross_tenant_invisible(
    runtime_role_url: str,
    action: str,
) -> None:
    tenant_a = f"tenant_turn_cancel_a_{uuid4().hex[:8]}"
    tenant_b = f"tenant_turn_cancel_b_{uuid4().hex[:8]}"
    script = textwrap.dedent(
        f"""
        from datetime import datetime, timedelta, timezone
        from fastapi.testclient import TestClient

        from app.core.principal_context import PrincipalContext, with_principal
        from app.core.security import issue_access_token
        from app.main import app
        from app.services.candidate_workspace import workspace_service
        from app.services.org_directory import ensure_organization
        from app.repositories.runtime import session_repository
        from helpers import create_frozen_session

        tenant_a = {tenant_a!r}
        tenant_b = {tenant_b!r}
        action = {action!r}
        candidate_id = "candidate_turn_cancel_rls"
        client = TestClient(app)
        ensure_organization(tenant_a)
        ensure_organization(tenant_b)

        def principal(tenant_id: str):
            return PrincipalContext(
                tenant_id=tenant_id,
                user_id=candidate_id,
                actor_type="candidate_session",
                roles=("candidate",),
            )

        def headers(tenant_id: str) -> dict[str, str]:
            token = issue_access_token(
                role="candidate",
                user_id=candidate_id,
                tenant_id=tenant_id,
            ).access_token
            return {{"Authorization": f"Bearer {{token}}"}}

        with with_principal(principal(tenant_a)):
            session = create_frozen_session(
                tenant_id=tenant_a,
                candidate_id=candidate_id,
                status="active",
                policy={{
                    "raw_content_opt_in": False,
                    "assistant_mode": "assessment_ai_assisted",
                    "workspace_runtime": "candidate_workspace",
                }},
            )
            message = workspace_service.append_message(
                session_id=str(session.id),
                role="candidate",
                body="Draft the kickoff note.",
                created_by_actor="candidate",
                created_by_subject=candidate_id,
            )
            session_repository.append_events(
                session.id,
                [{{
                    "event_type": "assistant_turn_started",
                    "occurred_at": datetime.now(timezone.utc) - timedelta(minutes=16),
                    "payload": {{
                        "actor_type": "assistant",
                        "assistant_turn_id": "turn-cancel-rls",
                        "request_message_id": message["message_id"],
                        "candidate_id": candidate_id,
                    }},
                }}],
                producer="assistant",
            )
            before_events = session_repository.list_events(session.id)

        def settle(tenant_id):
            if action == "expire":
                return client.get(
                    f"/v1/sessions/{{session.id}}/workspace/conversation",
                    headers=headers(tenant_id),
                )
            return client.post(
                f"/v1/sessions/{{session.id}}/workspace/assistant/turn/cancel",
                headers=headers(tenant_id),
                json={{"request_message_id": message["message_id"]}},
            )

        cross = settle(tenant_b)

        assert cross.status_code == 404, cross.text
        assert "turn-cancel-rls" not in cross.text
        with with_principal(principal(tenant_a)):
            after_events = session_repository.list_events(session.id)
        assert after_events == before_events
        assert not any(
            event["event_type"] == "assistant_turn_cancelled"
            for event in after_events
        )
        own = settle(tenant_a)
        assert own.status_code == 200, own.text
        with with_principal(principal(tenant_a)):
            own_events = session_repository.list_events(session.id)
        assert len(own_events) == len(before_events) + 1
        with with_principal(principal(tenant_a)):
            stop = session_repository.assistant_turn_stop_state(
                session.id, turn_id="turn-cancel-rls", request_message_id=message["message_id"],
            )
        assert stop == ("assistant_turn_orphaned" if action == "expire" else "cancelled")
        with with_principal(principal(tenant_b)):
            assert session_repository.assistant_turn_stop_state(
                session.id, turn_id="turn-cancel-rls", request_message_id=message["message_id"],
            ) is None
        if action == "expire":
            assert own.json()["active_turn"] is None
            assert own.json()["items"][-1]["error_code"] == "assistant_turn_orphaned"
            assert own.json()["items"][-1]["can_retry"] is True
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
        "assistant-turn cancel PostgreSQL isolation subprocess failed\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
