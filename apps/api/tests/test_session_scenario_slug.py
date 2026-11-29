from app.core.config import get_settings
from scenario_bundle_fixtures import bundle_library, imported, push
from test_scenario_bundle_push import _changed
from test_ws23_organizations import create_org
from test_ws23_scenarios import preview

__all__ = ["bundle_library"]


def read_session(client, launch):
    response = client.get(f"/v1/sessions/{launch['session_id']}", headers={
        "Authorization": f"Bearer {launch['access_token']}",
        "X-AIW-Org-Slug": launch["organization_slug"],
    })
    assert response.status_code == 200, response.text
    return response.json()


def test_read_scenario_slug_keeps_historical_copy(client, operator_headers, bundle_library, monkeypatch):
    org = create_org(client, operator_headers, slug="tryout")
    monkeypatch.setattr(get_settings(), "open_entry_org_slug", "tryout")
    scenario = imported(client, operator_headers, slug="scenario-slug-test")
    assigned = client.post("/v1/operator/tryout", headers=operator_headers, json={
        "scenario_id": scenario, "feedback_condition": "ai_feedback_chat",
    })
    assert assigned.status_code == 200, assigned.text
    entered = client.post("/v1/assessment-open-entry", json={
        "visitor_id": "7f3b9921-179a-4b38-ab38-8bba067d7e4f",
    })
    assert entered.status_code == 201, entered.text
    token = entered.json()["start_url"].split("token=", 1)[1]
    launched = client.post("/v1/assessment-launch", json={"token": token})
    assert launched.status_code == 201, launched.text
    launch = launched.json()
    original = read_session(client, launch)
    assert original["scenario_slug"] == "scenario-slug-test"

    pushed = push(client, operator_headers, scenario, _changed())
    assert pushed.status_code == 200, pushed.text
    assert pushed.json()["follow_latest"][0]["run_id"] == assigned.json()["run_id"]
    removed = client.delete(f"/v1/operator/organizations/{org['organization_id']}/scenarios/{scenario}",
                            headers=operator_headers)
    assert removed.status_code == 200, removed.text
    assert removed.json()["task_family_id"] != original["task_family_id"]
    historical = read_session(client, launch)
    assert historical["task_family_id"] == original["task_family_id"]
    assert historical["scenario_slug"] == "scenario-slug-test"


def test_read_scenario_slug_is_null_for_an_unassigned_family(client, operator_headers, bundle_library):
    scenario = imported(client, operator_headers)
    launched = preview(client, operator_headers, scenario)
    assert launched.status_code == 201, launched.text
    assert read_session(client, launched.json())["scenario_slug"] is None
