"""L541 under the runtime role: the reviewer profile counts only its own tenant's retired-score sessions."""
import os
import subprocess
import sys
import textwrap

import pytest

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_reviewer_profile_retired_count_keeps_tenant_scope(runtime_role_url):
    script = textwrap.dedent('''
        from datetime import datetime, timezone
        from uuid import uuid4
        from fastapi.testclient import TestClient
        from app.core.principal_context import PrincipalContext, with_principal
        from app.db.router import get_session_for_tenant
        from app.main import app
        from app.models.entities import SubmissionReviewModel
        from app.schemas.contracts import Interpretation, Report
        from app.services import staff_review_queries
        from app.services.org_directory import ensure_organization
        from helpers import create_frozen_session, persist_scored_result, steps_score
        from retired_rows import MOVES, store_retired_score
        from tests_tenancy_postgres.staff_identity import provisioned_access_token

        home, other = "retired_home_" + uuid4().hex, "retired_other_" + uuid4().hex
        reviewer = "shared_reviewer"

        def review(session_id, tenant):
            now = datetime.now(timezone.utc)
            with get_session_for_tenant(tenant) as db:
                db.add(SubmissionReviewModel(
                    id=str(uuid4()), tenant_id=tenant, session_id=str(session_id), reviewer_id=reviewer,
                    review_mode="blind_calibration", decision="approved",
                    dimension_scores=[{"name": "Discernment", "weight": 100, "score": 3.0}],
                    composite_score=3.0, created_at=now, updated_at=now))
                db.commit()

        def principal(tenant):
            return with_principal(PrincipalContext(tenant_id=tenant, user_id="seed", actor_type="staff", roles=("admin",)))

        for tenant in (home, other):
            ensure_organization(tenant)
            with principal(tenant):
                retired = create_frozen_session(tenant_id=tenant, status="scored")
                store_retired_score(retired.id, protocol=MOVES, tenant_id=tenant)
                review(retired.id, tenant)
        with principal(home):
            live = create_frozen_session(tenant_id=home, status="scored")
            score = steps_score(live.id)
            persist_scored_result(live.id, score, tenant_id=home, report=Report(
                session_id=live.id, score_result=score, interpretation=Interpretation(summary="Synthetic summary.")))
            review(live.id, home)
            # Under the home principal, the query bound to the other tenant finds no report.
            records = staff_review_queries.review_records(home, reviewer)
            with get_session_for_tenant(home) as db:
                assert db.execute(staff_review_queries.retired_score_sessions(records, home)).scalar_one() == 1
                assert db.execute(staff_review_queries.retired_score_sessions(records, other)).scalar_one() == 0

        def staff(tenant):
            token = provisioned_access_token(role="admin", user_id="admin_" + tenant, tenant_id=tenant).access_token
            return {"Authorization": "Bearer " + token}
        client = TestClient(app)
        home_profile = client.get(f"/v1/employer/reviewers/{reviewer}", headers=staff(home))
        assert home_profile.status_code == 200, home_profile.text
        assert home_profile.json()["retired_score_excluded_count"] == 1
        assert [(row["label"], row["n"]) for row in home_profile.json()["dim_bias"]] == [("Discernment", 1)]
        assert home_profile.json()["queue"]["done_count"] == 2
        other_profile = client.get(f"/v1/employer/reviewers/{reviewer}", headers=staff(other))
        assert other_profile.status_code == 200, other_profile.text
        assert (other_profile.json()["dim_bias"], other_profile.json()["retired_score_excluded_count"]) == ([], 1)
        assert other_profile.json()["queue"]["done_count"] == 1
    ''')
    env = {**os.environ, "AIW_DATABASE_URL": runtime_role_url, "AIW_DATABASE_OWNER_URL": "",
           "AIW_SKIP_STARTUP_PROBE": "false", "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
           "AIW_MODEL_PROVIDER": "smoke", "LITELLM_MODE": "PRODUCTION", "AIW_SESSION_EXECUTOR_BACKEND": "local_subprocess",
           "PYTHONPATH": os.pathsep.join(("apps/api", "apps/api/tests"))}
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
