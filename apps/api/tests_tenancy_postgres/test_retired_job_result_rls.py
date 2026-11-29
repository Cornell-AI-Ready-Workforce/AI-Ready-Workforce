"""L541 under the runtime role: a score job result reads under its own tenant only, and a legacy one answers 409."""
import os
import subprocess
import sys
import textwrap

import pytest

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_score_job_result_isolates_tenants_and_refuses_a_legacy_score(runtime_role_url):
    script = textwrap.dedent('''
        from uuid import uuid4
        from fastapi.testclient import TestClient
        from app.core.principal_context import PrincipalContext, with_principal
        from app.db.router import get_session_for_tenant
        from app.main import app
        from app.models.entities import ScoreResultModel
        from app.services.org_directory import ensure_organization
        from helpers import create_frozen_session, persist_scored_result, steps_score
        from retired_rows import JOB_PAYLOAD, LEGACY, detail, store_job, store_retired_score
        from tests_tenancy_postgres.staff_identity import provisioned_access_token

        home, other = "retired_home_" + uuid4().hex, "retired_other_" + uuid4().hex
        ensure_organization(home)
        ensure_organization(other)
        with with_principal(PrincipalContext(tenant_id=home, user_id="seed", actor_type="staff", roles=("admin",))):
            steps_session = create_frozen_session(tenant_id=home, status="scored")
            saved = persist_scored_result(steps_session.id, steps_score(steps_session.id), tenant_id=home)
            steps_job = store_job("score", steps_session.id, request={}, result=JOB_PAYLOAD,
                                  run_id=saved.score_run_id, tenant_id=home)
            legacy_session = create_frozen_session(tenant_id=home, status="scored")
            result_id = store_retired_score(legacy_session.id, protocol=LEGACY, tenant_id=home)
            with get_session_for_tenant(home) as db:
                legacy_run = db.get(ScoreResultModel, result_id).score_run_id
            legacy_job = store_job("score", legacy_session.id, request={}, result=JOB_PAYLOAD,
                                   run_id=legacy_run, tenant_id=home)

        def staff(tenant):
            token = provisioned_access_token(role="admin", user_id="admin_" + tenant, tenant_id=tenant).access_token
            return {"Authorization": "Bearer " + token}
        client = TestClient(app)
        home_read = client.get(f"/v1/jobs/{steps_job}/result", headers=staff(home))
        assert home_read.status_code == 200, home_read.text
        assert home_read.json()["result"]["overall_score"] == JOB_PAYLOAD["overall_score"]
        other_read = client.get(f"/v1/jobs/{steps_job}/result", headers=staff(other))
        assert other_read.status_code == 404, other_read.text
        legacy_read = client.get(f"/v1/jobs/{legacy_job}/result", headers=staff(home))
        assert legacy_read.status_code == 409, legacy_read.text
        assert (legacy_read.json()["error_code"], legacy_read.json()["detail"]) == (
            "scoring_protocol_retired", detail(LEGACY))
        assert client.get(f"/v1/jobs/{legacy_job}/result", headers=staff(other)).status_code == 404
    ''')
    env = {**os.environ, "AIW_DATABASE_URL": runtime_role_url, "AIW_DATABASE_OWNER_URL": "",
           "AIW_SKIP_STARTUP_PROBE": "false", "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
           "AIW_MODEL_PROVIDER": "smoke", "LITELLM_MODE": "PRODUCTION", "AIW_SESSION_EXECUTOR_BACKEND": "local_subprocess",
           "PYTHONPATH": os.pathsep.join(("apps/api", "apps/api/tests"))}
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
