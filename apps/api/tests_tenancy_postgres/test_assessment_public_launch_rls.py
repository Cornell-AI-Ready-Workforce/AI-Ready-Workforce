"""assessment magic-link launch must work unauthenticated under real Postgres RLS."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_public_assessment_launch_endpoint_resolves_token_under_rls(
    migrated_database_url: str,
    runtime_role_url: str,
) -> None:
    """The pilot magic-link path is unauthenticated, but still RLS-governed."""

    tenant_a_id = f"tenant_launch_a_{uuid4().hex[:8]}"
    tenant_b_id = f"tenant_launch_b_{uuid4().hex[:8]}"
    script = textwrap.dedent(
        f"""
        from uuid import UUID

        from fastapi.testclient import TestClient
        from sqlalchemy import create_engine, text

        from app.core.config import get_settings
        from app.core.principal_context import PrincipalContext, with_principal
        from tests_tenancy_postgres.staff_identity import provisioned_access_token
        from app.main import app
        from app.services.assessment_runs_tokens import _hash_token
        from app.repositories.store import store
        from app.services.org_directory import ensure_organization
        from helpers import create_candidate_workspace_family

        client = TestClient(app)

        runtime_engine = create_engine({runtime_role_url!r}, future=True)

        def staff_headers(tenant_id: str) -> dict[str, str]:
            token = provisioned_access_token(
                role="admin",
                user_id=f"launch_admin_{{tenant_id}}",
                tenant_id=tenant_id,
            ).access_token
            return {{"Authorization": f"Bearer {{token}}"}}

        def create_participant(tenant_id: str, label: str, email: str) -> dict[str, str]:
            ensure_organization(tenant_id)
            headers = staff_headers(tenant_id)
            with with_principal(
                PrincipalContext(
                    tenant_id=tenant_id,
                    user_id=f"launch_admin_{{tenant_id}}",
                    actor_type="staff",
                    roles=("admin",),
                )
            ):
                family = create_candidate_workspace_family(tenant_id=tenant_id)
            run = client.post(
                "/v1/assessment-runs",
                headers=headers,
                json={{
                    "title": f"RLS public launch regression {{tenant_id}}",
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
                headers=headers,
                json={{
                    "participant_label": label,
                    "participant_email": email,
                }},
            )
            assert participant.status_code == 201, participant.text
            body = participant.json()
            return {{
                "tenant_id": tenant_id,
                "run_id": run.json()["id"],
                "participant_id": body["id"],
                "launch_token": body["start_url"].split("token=", 1)[1],
            }}

        def visible_participants_for_launch_hash(token_hash: str) -> list[dict[str, str]]:
            with runtime_engine.begin() as conn:
                conn.execute(
                    text("SELECT set_config('app.assessment_launch_token_hash', :value, true)"),
                    {{"value": token_hash}},
                )
                return [
                    dict(row)
                    for row in conn.execute(
                        text(
                            "SELECT id, tenant_id, launch_token_hash "
                            "FROM assessment_participants ORDER BY tenant_id, id"
                        )
                    ).mappings()
                ]

        tenant_a = create_participant(
            {tenant_a_id!r},
            "Tenant A Launch Candidate",
            "tenant-a-launch-candidate@example.test",
        )
        tenant_b = create_participant(
            {tenant_b_id!r},
            "Tenant B Launch Candidate",
            "tenant-b-launch-candidate@example.test",
        )

        with runtime_engine.begin() as conn:
            is_nullable = conn.execute(
                text(
                    "SELECT is_nullable FROM information_schema.columns "
                    "WHERE table_schema = 'public' "
                    "AND table_name = 'assessment_participants' "
                    "AND column_name = 'launch_token_hash'"
                )
            ).scalar_one()
        assert is_nullable == "NO"

        bogus_token = "definitely-not-a-real-launch-token"
        bogus_launch = client.post("/v1/assessment-launch", json={{"token": bogus_token}})
        assert bogus_launch.status_code == 404, bogus_launch.text
        assert visible_participants_for_launch_hash(_hash_token(bogus_token)) == []

        assert client.post("/v1/assessment-launch", json={{"token": ""}}).status_code == 422
        assert visible_participants_for_launch_hash("") == []

        tenant_a_visible = visible_participants_for_launch_hash(_hash_token(tenant_a["launch_token"]))
        assert tenant_a_visible == [
            {{
                "id": tenant_a["participant_id"],
                "tenant_id": tenant_a["tenant_id"],
                "launch_token_hash": _hash_token(tenant_a["launch_token"]),
            }}
        ]
        assert all(row["id"] != tenant_b["participant_id"] for row in tenant_a_visible)

        launch = client.post("/v1/assessment-launch", json={{"token": tenant_a["launch_token"]}})
        assert launch.status_code == 201, launch.text
        body = launch.json()
        assert body["organization_id"] == tenant_a["tenant_id"]
        assert body["participant_id"] == tenant_a["participant_id"]
        assert body["session_start_url"].startswith(f"/session/{{body['session_id']}}/start")

        bootstrap = client.post(
            "/v1/auth/token",
            headers={{"X-Bootstrap-Token": "aiw-bootstrap-tenancy-test"}},
            json={{
                "role": "candidate",
                "user_id": "caller-asserted-candidate",
                "tenant_id": tenant_a["tenant_id"],
            }},
        )
        assert bootstrap.status_code == 404, bootstrap.text

        exchange = client.post(
            "/v1/auth/candidate-session-token",
            json={{
                "token": tenant_a["launch_token"],
                "candidate_id": "caller-asserted-candidate",
                "organization_id": tenant_b["tenant_id"],
                "session_id": tenant_b["participant_id"],
            }},
        )
        assert exchange.status_code == 201, exchange.text
        candidate_headers = {{
            "Authorization": f"Bearer {{exchange.json()['access_token']}}"
        }}
        session_read = client.get(
            f"/v1/sessions/{{body['session_id']}}",
            headers=candidate_headers,
        )
        assert session_read.status_code == 200, session_read.text
        assert session_read.json()["id"] == body["session_id"]
        assert session_read.json()["next_attempt_session_id"] is None

        other_launch = client.post("/v1/assessment-launch", json={{"token": tenant_b["launch_token"]}})
        assert other_launch.status_code == 201, other_launch.text
        other_read = client.get(
            f"/v1/sessions/{{other_launch.json()['session_id']}}",
            headers=candidate_headers,
        )
        assert other_read.status_code == 404, other_read.text
        # A linked participant ID cannot expose another tenant's session through this field.
        with with_principal(PrincipalContext(
            tenant_id=tenant_a["tenant_id"], user_id="launch_admin", actor_type="staff", roles=("admin",),
        )):
            participant_id = UUID(tenant_a["participant_id"])
            participant = store.assessment_participants[participant_id]
            participant["launch_metadata"] = {{
                **participant["launch_metadata"],
                "next_attempt_participant_id": tenant_b["participant_id"],
            }}
            store.assessment_participants[participant_id] = participant
        linked_read = client.get(f"/v1/sessions/{{body['session_id']}}", headers=candidate_headers)
        assert linked_read.status_code == 200, linked_read.text
        assert linked_read.json()["next_attempt_session_id"] is None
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
        "public assessment launch subprocess failed\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
