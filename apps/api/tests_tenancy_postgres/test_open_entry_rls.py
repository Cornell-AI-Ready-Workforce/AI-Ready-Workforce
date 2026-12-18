"""Open entry must stay tenant-scoped under real Postgres RLS."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_open_entry_mints_into_configured_tenant_only(
    migrated_database_url: str,
    runtime_role_url: str,
) -> None:
    """The unauthenticated entry endpoint writes only into the configured
    tenant, the row is invisible to another tenant's staff, and a repeat
    arrival resumes instead of duplicating."""

    tenant_open_id = f"tenant_open_{uuid4().hex[:8]}"
    tenant_other_id = f"tenant_other_{uuid4().hex[:8]}"
    script = textwrap.dedent(
        f"""
        from fastapi.testclient import TestClient
        from sqlalchemy import create_engine, text

        from app.core.config import get_settings
        from app.core.principal_context import PrincipalContext, with_principal
        from tests_tenancy_postgres.staff_identity import provisioned_access_token
        from app.main import app
        from app.services.org_directory import ensure_organization
        from helpers import create_candidate_workspace_family

        client = TestClient(app)
        settings = get_settings()

        runtime_engine = create_engine({runtime_role_url!r}, future=True)

        def staff_headers(tenant_id: str) -> dict[str, str]:
            token = provisioned_access_token(
                role="admin",
                user_id=f"open_admin_{{tenant_id}}",
                tenant_id=tenant_id,
            ).access_token
            return {{"Authorization": f"Bearer {{token}}"}}

        def create_run(tenant_id: str) -> str:
            ensure_organization(tenant_id)
            with with_principal(
                PrincipalContext(
                    tenant_id=tenant_id,
                    user_id=f"open_admin_{{tenant_id}}",
                    actor_type="staff",
                    roles=("admin",),
                )
            ):
                family = create_candidate_workspace_family(tenant_id=tenant_id)
            run = client.post(
                "/v1/assessment-runs",
                headers=staff_headers(tenant_id),
                json={{
                    "title": f"RLS open entry regression {{tenant_id}}",
                    "task_family_id": str(family.id),
                    "panel_study": False,
                    "policy": {{
                        "condition_assignment": "fixed",
                        "feedback_condition": "ai_feedback",
                    }},
                }},
            )
            assert run.status_code == 201, run.text
            return run.json()["id"]

        open_run_id = create_run({tenant_open_id!r})
        practice_run_id = create_run({tenant_open_id!r})
        assert practice_run_id != open_run_id
        ensure_organization({tenant_other_id!r})

        from app.db.session import SessionLocal
        from app.models.organizations import OrganizationModel
        settings.open_entry_org_slug = 'open-' + {tenant_open_id!r}
        with SessionLocal.begin() as db:
            target = db.get(OrganizationModel, {tenant_open_id!r})
            target.slug = settings.open_entry_org_slug
            target.open_entry_run_id = open_run_id

        from uuid import uuid4
        from sqlalchemy.orm import Session
        from app.models.assessments import AssessmentRunModel, ScenarioAssignmentModel
        owner = create_engine({migrated_database_url!r})
        with Session(owner) as db:
            run = db.get(AssessmentRunModel, practice_run_id)
            db.add(ScenarioAssignmentModel(
                id=str(uuid4()), tenant_id={tenant_open_id!r}, scenario_id=str(uuid4()),
                scenario_name="FAQ", scenario_slug="customer-faq", source_version=1,
                tryout_key="customer-faq", mode="follow_latest", task_family_id=run.task_family_id,
                run_id=practice_run_id, task_count=1, assigned_by="test", idempotency_key=str(uuid4()),
            ))
            db.commit()
        owner.dispose()
        visitor = {{
            "visitor_id": "7f3b9921-179a-4b38-ab38-8bba067d7e4f",
        }}
        entered = client.post("/v1/assessment-open-entry", json=visitor)
        assert entered.status_code == 201, entered.text
        start_url = entered.json()["start_url"]

        again = client.post("/v1/assessment-open-entry", json=visitor)
        assert again.status_code == 200, again.text
        assert again.json()["start_url"] == start_url

        keyed = {{**visitor, "key": "customer-faq"}}
        practice = client.post("/v1/assessment-open-entry", json=keyed)
        assert practice.status_code == 201, practice.text
        practice_url = practice.json()["start_url"]
        assert practice_url != start_url
        replay = client.post("/v1/assessment-open-entry", json=keyed)
        assert replay.status_code == 200 and replay.json()["start_url"] == practice_url, replay.text
        missing = client.post("/v1/assessment-open-entry", json={{**visitor, "key": "public-notice"}})
        assert missing.status_code == 503, missing.text
        assert missing.json()["detail"] == "Tryout entry is not configured"

        # The row landed in the configured tenant, exactly once.
        open_list = client.get(
            f"/v1/assessment-runs/{{open_run_id}}",
            headers=staff_headers({tenant_open_id!r}),
        )
        assert open_list.status_code == 200, open_list.text
        participants = open_list.json()["participants"]
        assert len(participants) == 1

        # Another tenant's staff cannot see the study run or its participant.
        cross = client.get(
            f"/v1/assessment-runs/{{open_run_id}}",
            headers=staff_headers({tenant_other_id!r}),
        )
        assert cross.status_code == 404, cross.text

        # Under the runtime role with no tenant/token GUC, the participant
        # row is invisible (forced RLS default-deny).
        with runtime_engine.begin() as conn:
            visible = conn.execute(
                text("SELECT count(*) FROM assessment_participants")
            ).scalar_one()
        assert visible == 0

        # The minted token launches through the unchanged public exchange.
        token = start_url.split("token=", 1)[1]
        launch = client.post("/v1/assessment-launch", json={{"token": token}})
        assert launch.status_code == 201, launch.text
        assert launch.json()["organization_id"] == {tenant_open_id!r}
        assert launch.json()["run_id"] == open_run_id
        practice_token = practice_url.split("token=", 1)[1]
        practice_launch = client.post("/v1/assessment-launch", json={{"token": practice_token}})
        assert practice_launch.status_code == 201, practice_launch.text
        assert practice_launch.json()["organization_id"] == {tenant_open_id!r}
        assert practice_launch.json()["run_id"] == practice_run_id

        # Even a known token cannot resume after the configured tenant changes.
        settings.open_entry_org_slug = 'open-' + {tenant_other_id!r}
        with SessionLocal.begin() as db:
            target = db.get(OrganizationModel, {tenant_other_id!r})
            target.slug = settings.open_entry_org_slug
            target.open_entry_run_id = open_run_id
        denied = client.post("/v1/assessment-open-entry", json=keyed)
        assert denied.status_code == 503, denied.text
        assert denied.json()["detail"] == "Tryout entry is not configured"
        spoofed = client.post("/v1/assessment-open-entry", json={{**keyed, "org_slug": "another-org"}})
        assert spoofed.status_code == 422, spoofed.text
        wrong_tenant = client.post("/v1/assessment-open-entry", json=visitor)
        assert wrong_tenant.status_code == 503, wrong_tenant.text

        # A run owned by another tenant cannot mint a new participant either.
        new_visitor = {{"visitor_id": "e236ca90-4450-4d3d-a7b0-36520f767e8a"}}
        wrong_run = client.post("/v1/assessment-open-entry", json=new_visitor)
        assert wrong_run.status_code == 503, wrong_run.text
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

    assert result.returncode == 0, f"open entry subprocess failed\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
