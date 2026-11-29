"""Published-family sync paths remain tenant-invisible under forced RLS."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_published_family_sync_rejects_cross_tenant_principal(
    migrated_database_url: str,
    runtime_role_url: str,
) -> None:
    tenant_a = f"tenant_family_sync_a_{uuid4().hex[:8]}"
    tenant_b = f"tenant_family_sync_b_{uuid4().hex[:8]}"
    script = textwrap.dedent(
        f"""
        from fastapi.testclient import TestClient
        from uuid import uuid4

        from app.core.principal_context import PrincipalContext, with_principal
        from tests_tenancy_postgres.staff_identity import provisioned_access_token
        from app.main import app
        from app.schemas.cases import Rubric
        from app.services.org_directory import ensure_organization
        from app.repositories.runtime import case_repository
        from app.services.case_blueprints import compile_case_blueprint
        from app.repositories.store import store
        from test_authored_manifest_generation import _authored_rubric
        from helpers import create_candidate_workspace_family
        from family_unit import attach_unit

        tenant_a = {tenant_a!r}
        tenant_b = {tenant_b!r}
        ensure_organization(tenant_a)
        ensure_organization(tenant_b)
        with with_principal(
            PrincipalContext(
                tenant_id=tenant_a,
                user_id="family_sync_owner",
                actor_type="staff",
                roles=("admin",),
            )
        ):
            family = create_candidate_workspace_family(tenant_id=tenant_a)
            family.generation_diagnostics["generation_mode"] = "authored"
            case_repository.save_task_family(family)
            # Activation checks the family's unit: the pack gains deliverable templates and the flow its roles.
            attach_unit(family.id)
            family = case_repository.get_task_family(family.id)
            case = case_repository.get_case(family.case_id)
            pack_id = family.flow_config.attempts[0].source_pack_id
            payload = {{
                "variant_count": 1,
                "authored_content": {{"attempts": {{"attempt_1": {{"variants": [{{
                    "prompt": family.variants[0].prompt,
                    "skill": compile_case_blueprint(case).skill_plan[0],
                    "difficulty_level": "foundation", "estimated_minutes": 20,
                }}]}}}}, "rubric": _authored_rubric()}},
                "flow_config": family.flow_config.model_dump(mode="json"),
                "source_packs": {{"attempt_1": store.source_packs[pack_id]["materials"]}},
                "review_note": "Named owner activation.",
            }}

        token = provisioned_access_token(
            role="admin",
            user_id="family_sync_intruder",
            tenant_id=tenant_b,
        ).access_token
        headers = {{"Authorization": f"Bearer {{token}}"}}
        client = TestClient(app)

        content = client.post(
            f"/v1/task-families/{{family.id}}/activate",
            headers=headers,
            json={{"variant_count": 1, "authored_content": {{}}, "flow_config": {{}},
                "source_packs": {{}}, "review_note": "Cross-tenant attempt."}},
        )
        assert content.status_code == 404, content.text
        lifecycle = client.post(f"/v1/task-families/{{family.id}}/lifecycle", headers=headers,
            json={{"template_lifecycle_status": "deprecated", "change_reason": "Cross-tenant attempt."}})
        assert lifecycle.status_code == 404, lifecycle.text
        owner_token = provisioned_access_token(role="admin", user_id="family_sync_owner", tenant_id=tenant_a).access_token
        activated = client.post(f"/v1/task-families/{{family.id}}/activate",
            headers={{"Authorization": f"Bearer {{owner_token}}"}}, json=payload)
        assert activated.status_code == 200, activated.text
        with with_principal(PrincipalContext(tenant_id=tenant_a, user_id="owner",
                actor_type="staff", roles=("admin",))):
            assert store.rubrics[family.rubric_id]["owner_tenant_id"] == tenant_a
            before_lifecycle = case_repository.get_task_family(family.id).model_dump(mode="json")
            lifecycle = client.post(f"/v1/task-families/{{family.id}}/lifecycle",
                headers={{"Authorization": f"Bearer {{owner_token}}"}},
                json={{"template_lifecycle_status": "deprecated", "change_reason": "Owner review."}})
            assert lifecycle.status_code == 200, lifecycle.text
            assert lifecycle.json() == {{**before_lifecycle, "template_lifecycle_status": "deprecated"}}
            audits = [row for row in store.audit_logs if row["resource_type"] == "task_family_lifecycle"]
            assert len(audits) == 1
            assert audits[0]["metadata"]["change_reason"] == "Owner review."
        with with_principal(PrincipalContext(tenant_id=tenant_b, user_id="intruder",
                actor_type="staff", roles=("admin",))):
            assert case_repository.get_rubric(family.rubric_id) is None
            foreign_rubric = Rubric.model_validate(_authored_rubric())
            case_repository.save_rubric(foreign_rubric, owner_tenant_id=tenant_b)
        with with_principal(PrincipalContext(tenant_id=tenant_a, user_id="owner",
                actor_type="staff", roles=("admin",))):
            before = store.task_families[family.id]
            for rubric_id in (foreign_rubric.id, uuid4()):
                payload["flow_config"]["attempts"][0].update(
                    rubric_behavior="swapped", rubric_id=str(rubric_id))
                rejected = client.post(f"/v1/task-families/{{family.id}}/activate",
                    headers={{"Authorization": f"Bearer {{owner_token}}"}}, json=payload)
                assert rejected.status_code == 400, rejected.text
                assert rejected.json()["detail"] == "activation_attempt_rubric_not_found_for_tenant:attempt_1"
                assert store.task_families[family.id] == before
            unowned = Rubric.model_validate(_authored_rubric())
            try:
                case_repository.save_rubric(unowned, owner_tenant_id=None)
            except ValueError as exc:
                assert str(exc) == "rubric_owner_tenant_required"
            else:
                raise AssertionError("NULL-owner rubric write succeeded")
            assert store.rubrics.get(unowned.id) is None
        assert case_repository.get_rubric(family.rubric_id) is None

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
                    env.get("PYTHONPATH"),
                )
                if part
            ),
        }
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=os.getcwd(),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
