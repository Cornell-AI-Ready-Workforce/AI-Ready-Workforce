"""Randomized run launches serialize condition assignment under PostgreSQL."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_randomized_launches_assign_twelve_concurrent_participants_with_bounded_pool(
    runtime_role_url: str,
) -> None:
    tenant_id = f"tenant_launch_serial_{uuid4().hex[:8]}"
    script = textwrap.dedent(
        f"""
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from uuid import UUID

        from fastapi.testclient import TestClient

        from app.core.config import get_settings
        from app.core.principal_context import PrincipalContext, with_principal
        from tests_tenancy_postgres.staff_identity import provisioned_access_token
        from app.main import app
        from app.services import assessment_runs_assignment as assignment
        from app.services.assessment_runs_lifecycle import launch_assessment_session
        from app.services.org_directory import ensure_organization
        from app.repositories.runtime import session_repository
        from helpers import create_two_attempt_candidate_workspace_family

        tenant_id = {tenant_id!r}
        ensure_organization(tenant_id)
        principal = PrincipalContext(
            tenant_id=tenant_id,
            user_id="launch_serial_admin",
            actor_type="staff",
            roles=("admin",),
        )
        with with_principal(principal):
            family = create_two_attempt_candidate_workspace_family(tenant_id=tenant_id)

        token = provisioned_access_token(
            role="admin",
            user_id="launch_serial_admin",
            tenant_id=tenant_id,
        ).access_token
        headers = {{"Authorization": f"Bearer {{token}}"}}
        client = TestClient(app)
        assignment.secrets.choice = lambda values: "self_reflection"

        run = client.post(
            "/v1/assessment-runs",
            headers=headers,
            json={{
                "title": "Concurrent randomized launch",
                "task_family_id": str(family.id),
                "policy": {{"condition_assignment": "randomized"}},
            }},
        )
        assert run.status_code == 201, run.text
        launch_tokens = []
        for participant_index in range(12):
            participant = client.post(
                f"/v1/assessment-runs/{{run.json()['id']}}/participants",
                headers=headers,
                json={{
                    "participant_label": f"Concurrent {{participant_index}}",
                    "participant_email": f"concurrent-{{participant_index}}@example.test",
                }},
            )
            assert participant.status_code == 201, participant.text
            launch_tokens.append(
                participant.json()["start_url"].split("token=", 1)[1]
            )

        barrier = Barrier(12)

        def launch(token: str):
            barrier.wait(timeout=10)
            return launch_assessment_session(token=token)[0]

        with ThreadPoolExecutor(max_workers=12) as executor:
            launches = list(executor.map(launch, launch_tokens))

        with with_principal(principal):
            conditions = [
                session_repository.get_session(UUID(str(launch.session_id))).policy[
                    "feedback_condition"
                ]
                for launch in launches
            ]
        assert len(conditions) == 12, conditions
        assert set(conditions) <= {{"ai_feedback", "self_reflection"}}, conditions
        """
    )
    env = os.environ.copy()
    env.update(
        {
            "AIW_DATABASE_URL": runtime_role_url,
            "AIW_DATABASE_POOL_SIZE": "5",
            "AIW_DATABASE_MAX_OVERFLOW": "5",
            "AIW_DATABASE_POOL_TIMEOUT_SECONDS": "10",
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
        "assessment launch serialization subprocess failed\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
