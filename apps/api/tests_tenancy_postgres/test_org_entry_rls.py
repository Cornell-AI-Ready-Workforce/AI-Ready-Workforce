"""Org entry resolves directory scope before touching forced-RLS run data."""
import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_org_entry_ownership_under_runtime_role(migrated_database_url, runtime_role_url):
    suffix = uuid4().hex[:8]
    script = textwrap.dedent('''
        import os
        from uuid import uuid4
        from fastapi.testclient import TestClient
        from sqlalchemy import create_engine, text
        from app.core.config import get_settings
        from app.core.principal_context import PrincipalContext, with_principal
        from app.main import app
        from app.services.org_directory import ensure_organization
        from tests_tenancy_postgres.staff_identity import provisioned_access_token
        from helpers import create_candidate_workspace_family

        client = TestClient(app)
        settings = get_settings()
        settings.platform_operator_emails = ["operator@cornell.edu"]
        settings.platform_operator_password = "operator-password-test"
        operator = client.post("/v1/auth/operator-token", json={
            "email": "operator@cornell.edu", "password": "operator-password-test",
        })
        assert operator.status_code == 201, operator.text
        headers = {"Authorization": "Bearer " + operator.json()["access_token"]}
        suffix = os.environ["ENTRY_TEST_SUFFIX"]
        tenants = ["entry_a_" + suffix, "entry_b_" + suffix]
        slugs = ["entry-a-" + suffix, "entry-b-" + suffix]
        runs = []
        for tenant, slug in zip(tenants, slugs):
            ensure_organization(tenant, slug=slug)
            with with_principal(PrincipalContext(tenant_id=tenant, user_id="admin", actor_type="staff", roles=("admin",))):
                family = create_candidate_workspace_family(tenant_id=tenant)
            token = provisioned_access_token(role="admin", user_id="admin_" + tenant, tenant_id=tenant).access_token
            run = client.post("/v1/assessment-runs", headers={"Authorization": "Bearer " + token}, json={
                "title": "Org entry", "task_family_id": str(family.id),
                "policy": {"condition_assignment": "fixed", "feedback_condition": "ai_feedback"},
            })
            assert run.status_code == 201, run.text
            runs.append(run.json()["id"])
        empty = dict(study_entry_run_id=None, open_entry_run_id=None,
                     study_completion_redirect_url=None, study_completion_code=None)
        owner = create_engine(os.environ["AIW_DATABASE_OWNER_URL"])
        runtime = create_engine(os.environ["AIW_DATABASE_URL"])
        for kind in ("study", "open"):
            field = kind + "_entry_run_id"
            path = "/v1/assessment-" + kind + "-entry"
            payload = dict(participant_id="participant", assignment_id="assignment", project_id="project") if kind == "study" else dict(visitor_id=str(uuid4()))
            for tenant, run in zip(tenants, runs):
                response = client.put("/v1/operator/organizations/" + tenant + "/entry", headers=headers, json={**empty, field: run})
                assert response.status_code == 200, response.text
            rejected = client.put("/v1/operator/organizations/" + tenants[0] + "/entry", headers=headers, json={**empty, field: runs[1]})
            assert rejected.status_code == 422, rejected.text
            entries = [client.post(path, json={**payload, "org_slug": slug}) for slug in slugs]
            for tenant, run, entry in zip(tenants, runs, entries):
                assert entry.status_code == 201, entry.text
                launch = client.post("/v1/assessment-launch", json={"token": entry.json()["start_url"].split("token=", 1)[1]})
                assert launch.status_code == 201, launch.text
                assert launch.json()["organization_id"] == tenant
                assert launch.json()["run_id"] == run
                if kind == "open" and tenant == tenants[1]:
                    state = launch.json()
                    preflight = client.post("/v1/sessions/" + state["session_id"] + "/events",
                        headers={"Authorization": "Bearer " + state["access_token"]},
                        json={"events": [{"event_type": "candidate_preflight_acknowledged", "payload": {}}]})
                    assert preflight.status_code == 202, preflight.text
            # B's known token must not resume through A after directory corruption.
            with owner.begin() as db:
                db.execute(text("UPDATE organizations SET " + field + "=:run WHERE id=:tenant"), {"run": runs[1], "tenant": tenants[0]})
            denied = client.post(path, json={**payload, "org_slug": slugs[0]})
            assert denied.status_code == 404, denied.text
            if kind == "open":
                view_headers = {"x-aiw-org-slug": slugs[0], "x-aiw-open-visitor": payload["visitor_id"]}
                denied_view = client.get(path, headers=view_headers)
                assert denied_view.status_code == 404, denied_view.text
                valid_view = client.get(path, headers={**view_headers, "x-aiw-org-slug": slugs[1]})
                assert valid_view.status_code == 200, valid_view.text
                assert valid_view.json()["mode"] == "begin"
                assert valid_view.json()["resume_surface"] == "launch"
            with runtime.begin() as db:
                db.execute(text("SELECT set_config('app.current_tenant_id', :tenant, true)"), {"tenant": tenants[0]})
                assert db.execute(text("SELECT count(*) FROM assessment_participants WHERE run_id=:run"), {"run": runs[1]}).scalar_one() == 0
        owner.dispose()
        runtime.dispose()
    ''')
    env = {**os.environ,
           "ENTRY_TEST_SUFFIX": suffix,
           "AIW_DATABASE_URL": runtime_role_url,
           "AIW_DATABASE_OWNER_URL": migrated_database_url,
           "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
           "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
           "AIW_MODEL_PROVIDER": "smoke",
           "AIW_LITELLM_BASE_URL": "https://litellm.local/v1",
           "AIW_LITELLM_API_KEY": "sk-tenancy-test",
           "AIW_SESSION_EXECUTOR_BACKEND": "local_subprocess",
           "PYTHONPATH": os.pathsep.join(["apps/api", "apps/api/tests", os.environ.get("PYTHONPATH", "")])}
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
