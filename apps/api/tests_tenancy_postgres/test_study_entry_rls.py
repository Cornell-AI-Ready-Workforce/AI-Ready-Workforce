"""Study-URL entry (WS19 P-7) must stay tenant-scoped under real Postgres RLS."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_study_entry_mints_into_configured_tenant_only(
    migrated_database_url: str,
    runtime_role_url: str,
) -> None:
    """The unauthenticated entry endpoint writes only into the configured
    tenant, the row is invisible to another tenant's staff, and a repeat
    arrival resumes instead of duplicating."""

    tenant_study_id = f"tenant_study_{uuid4().hex[:8]}"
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
        from app.services.assessment_runs_entry import verify_study_scoring_unit
        from aiw_scoring.engine_api import unit_sha256
        from fastapi import HTTPException
        from helpers import create_candidate_workspace_family

        client = TestClient(app)
        settings = get_settings()

        runtime_engine = create_engine({runtime_role_url!r}, future=True)

        def staff_headers(tenant_id: str) -> dict[str, str]:
            token = provisioned_access_token(
                role="admin",
                user_id=f"study_admin_{{tenant_id}}",
                tenant_id=tenant_id,
            ).access_token
            return {{"Authorization": f"Bearer {{token}}"}}

        def create_run(tenant_id: str) -> str:
            ensure_organization(tenant_id)
            with with_principal(
                PrincipalContext(
                    tenant_id=tenant_id,
                    user_id=f"study_admin_{{tenant_id}}",
                    actor_type="staff",
                    roles=("admin",),
                )
            ):
                family = create_candidate_workspace_family(tenant_id=tenant_id)
                settings.study_scoring_unit_sha256 = unit_sha256(family.scoring_unit.model_dump(mode="json"))
            run = client.post(
                "/v1/assessment-runs",
                headers=staff_headers(tenant_id),
                json={{
                    "title": f"RLS study entry regression {{tenant_id}}",
                    "task_family_id": str(family.id),
                    "panel_study": True,
                    "policy": {{
                        "condition_assignment": "fixed",
                        "feedback_condition": "ai_feedback",
                    }},
                }},
            )
            assert run.status_code == 201, run.text
            return run.json()["id"]

        study_run_id = create_run({tenant_study_id!r})
        ensure_organization({tenant_other_id!r})

        settings.study_entry_tenant_id = {tenant_study_id!r}
        settings.study_entry_run_id = study_run_id
        verify_study_scoring_unit()
        settings.study_entry_tenant_id = {tenant_other_id!r}
        try:
            verify_study_scoring_unit()
        except HTTPException as exc:
            assert exc.status_code == 404
        else:
            raise AssertionError("study check read another tenant's run")
        settings.study_entry_tenant_id = {tenant_study_id!r}

        connect_ids = {{
            "participant_id": "cnctrls7f3b9921",
            "assignment_id": "asgnrls58c174ca",
            "project_id": "projrls019ff6ac",
        }}
        entered = client.post("/v1/assessment-study-entry", json=connect_ids)
        assert entered.status_code == 201, entered.text
        start_url = entered.json()["start_url"]

        again = client.post("/v1/assessment-study-entry", json=connect_ids)
        assert again.status_code == 200, again.text
        assert again.json()["start_url"] == start_url

        # The row landed in the configured tenant, exactly once.
        study_list = client.get(
            f"/v1/assessment-runs/{{study_run_id}}",
            headers=staff_headers({tenant_study_id!r}),
        )
        assert study_list.status_code == 200, study_list.text
        participants = study_list.json()["participants"]
        assert len(participants) == 1

        # Another tenant's staff cannot see the study run or its participant.
        cross = client.get(
            f"/v1/assessment-runs/{{study_run_id}}",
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
        assert launch.json()["organization_id"] == {tenant_study_id!r}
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
        "study entry subprocess failed\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
