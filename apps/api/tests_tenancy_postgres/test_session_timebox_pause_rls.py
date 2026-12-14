import os
import subprocess
import sys
import textwrap

import pytest

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_pause_and_resume_are_tenant_and_candidate_scoped(runtime_role_url):
    script = textwrap.dedent("""
        from uuid import uuid4
        from fastapi.testclient import TestClient
        from app.core.principal_context import PrincipalContext, with_principal
        from app.core.security import issue_access_token
        from app.main import app
        from app.services.org_directory import ensure_organization
        from app.repositories.runtime import session_repository
        from helpers import create_frozen_session

        tenant_a, tenant_b = (f"tenant_pause_{uuid4().hex[:8]}" for _ in range(2))
        ensure_organization(tenant_a)
        ensure_organization(tenant_b)
        owner = PrincipalContext(tenant_id=tenant_a, user_id="owner",
                                 actor_type="candidate_session", roles=("candidate",))
        with with_principal(owner):
            session = create_frozen_session(tenant_id=tenant_a, candidate_id="owner", status="active",
                                            policy={"time_limit_minutes": 5})
            session_repository.append_events(session.id, [{
                "event_type": "session_started", "payload": {"source": "preflight_accepted"},
            }], producer="session_lifecycle")

        client = TestClient(app)
        for action in ("pause", "resume"):
            url = f"/v1/sessions/{session.id}/timebox/{action}"
            with with_principal(owner):
                before = session_repository.list_events(session.id)
            for tenant, subject, expected in ((tenant_b, "owner", 404), (tenant_a, "other", 403),
                                              (tenant_a, "owner", 200)):
                token = issue_access_token(role="candidate", user_id=subject, tenant_id=tenant).access_token
                result = client.post(url, headers={"Authorization": f"Bearer {token}"})
                assert result.status_code == expected, result.text
                with with_principal(owner):
                    after = session_repository.list_events(session.id)
                if expected != 200:
                    assert after == before
                else:
                    assert after[:-1] == before
                    assert after[-1]["event_type"] == f"session_timebox_{action}d"
    """)
    env = {
        **os.environ,
        "AIW_DATABASE_URL": runtime_role_url,
        "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
        "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
        "AIW_MODEL_PROVIDER": "smoke",
        "AIW_LITELLM_BASE_URL": "https://litellm.local/v1",
        "AIW_LITELLM_API_KEY": "sk-tenancy-test",
        "PYTHONPATH": os.pathsep.join(["apps/api", "apps/api/tests", os.environ.get("PYTHONPATH", "")]),
    }
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
