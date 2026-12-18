"""Use the non-owner role for every request, including the initial assignment."""
import os
import subprocess
import sys
import textwrap

import pytest


@pytest.mark.tenancy
@pytest.mark.postgres
def test_operator_manages_practice_entry_under_forced_rls(runtime_role_url):
    script = textwrap.dedent("""
        from uuid import uuid4

        from fastapi.testclient import TestClient

        from app.core.config import get_settings
        from app.main import app
        from scenario_bundle_fixtures import imported
        from test_ws23_organizations import create_org

        client = TestClient(app)
        token = client.post("/v1/auth/operator-token", json={
            "email": "operator@cornell.edu", "password": "operator-password-test",
        })
        assert token.status_code == 201, token.text
        headers = {"Authorization": "Bearer " + token.json()["access_token"]}
        library = client.post("/v1/operator/scenario-library", headers=headers)
        assert library.is_success, library.text
        settings = get_settings()
        slug = "tryout-" + uuid4().hex[:8]
        settings.open_entry_org_slug = slug
        org = create_org(client, headers, slug=slug)
        key = "customer-faq"
        # The suite shares one library. Removing a tryout link leaves its scenario registered.
        scenario = imported(
            client, headers, slug=key, key=uuid4().hex,
            availability="restricted", organization_id=org["organization_id"],
        )
        path = "/v1/operator/tryout"
        entries = path + "/entries"

        def listed():
            response = client.get(entries, headers=headers)
            assert response.status_code == 200, response.text
            return response.json()

        assert listed() == []
        result = client.post(path, headers=headers, json={"key": key, "scenario_id": scenario})
        assert result.status_code == 200, result.text
        saved = result.json()
        assert saved["organization_id"] == org["organization_id"]
        assert saved["key"] == key and saved["run_id"]
        assert listed() == [saved]

        other = "other-" + uuid4().hex[:8]
        other_id = create_org(client, headers, slug=other)["organization_id"]
        settings.open_entry_org_slug = other
        assert listed() == []
        assert client.delete(entries + "/" + key, headers=headers).status_code == 404

        settings.open_entry_org_slug = slug
        assert listed() == [saved]
        removed = client.delete(entries + "/" + key, headers=headers)
        assert removed.status_code == 200, removed.text
        assert removed.json() == saved
        assert listed() == []
        options = client.get(f"/v1/operator/organizations/{other_id}/scenario-options", headers=headers)
        assert options.status_code == 200, options.text
        assert scenario not in {item["id"] for item in options.json()["items"]}
    """)
    env = {
        **os.environ,
        "AIW_DATABASE_URL": runtime_role_url,
        "AIW_DATABASE_OWNER_URL": "",
        "AIW_SKIP_STARTUP_PROBE": "false",
        "AIW_PLATFORM_OPERATOR_EMAILS": '["operator@cornell.edu"]',
        "AIW_PLATFORM_OPERATOR_PASSWORD": "operator-password-test",
        "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
        "AIW_MODEL_PROVIDER": "smoke",
        "PYTHONPATH": os.pathsep.join(("apps/api", "apps/api/tests")),
    }
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=180)
    assert result.returncode == 0, result.stdout + result.stderr
