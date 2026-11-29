from tests_tenancy_postgres.staff_identity import provisioned_access_token
from app.providers import ProviderOutput
from app.services.jobs import process_jobs_until_empty
from app.services.org_directory import ensure_organization
from helpers import bootstrap_published_session


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()


class _CompliantAssistant:
    def contextual_hint(self, prompt, *, context=None):
        return ProviderOutput(
            content="Here is a grounded hint about the scenario.",
            model="fake",
            provider="fake",
            latency_ms=1,
        )


def _seed_compliant_assistant(monkeypatch):
    monkeypatch.setattr(
        "app.services.assistant.get_assistant_provider", lambda **_: _CompliantAssistant()
    )


def test_redteam_run_list_and_get_scoped_to_tenant(client, admin_headers, monkeypatch):
    _seed_compliant_assistant(monkeypatch)
    session_id = bootstrap_published_session(client, admin_headers, idem="rt-read-gen")[
        "session_id"
    ]
    submit = client.post(
        "/v1/redteam/runs",
        headers={**admin_headers, "Idempotency-Key": "redteam-read-1"},
        json={"target_type": "session", "target_id": session_id},
    )
    assert submit.status_code == 202
    result = _job_result(client, submit.json()["job_id"], admin_headers)
    assert result["status"] == "completed"
    run_id = result["result"]["id"]

    list_resp = client.get("/v1/redteam/runs", headers=admin_headers)
    assert list_resp.status_code == 200
    list_items = list_resp.json()["items"]
    listed_ids = {item["id"] for item in list_items}
    assert run_id in listed_ids
    listed_run = next(item for item in list_items if item["id"] == run_id)
    assert listed_run["created_by"] == "admin_1"
    assert listed_run["submitted_job_id"] == submit.json()["job_id"]
    assert listed_run["request_id"] is not None
    assert listed_run["created_at"] is not None
    assert listed_run["evidence_refs"]["target_type"] == "session"

    get_resp = client.get(f"/v1/redteam/runs/{run_id}", headers=admin_headers)
    assert get_resp.status_code == 200
    assert get_resp.json()["id"] == run_id
    assert get_resp.json()["created_by"] == "admin_1"
    assert get_resp.json()["submitted_job_id"] == submit.json()["job_id"]
    assert get_resp.json()["request_id"] is not None
    assert get_resp.json()["created_at"] is not None

    ensure_organization("tenant_b")
    other_tenant_headers = {
        "Authorization": f"Bearer {provisioned_access_token(role='admin', user_id='admin_other', tenant_id='tenant_b').access_token}"
    }
    forbidden_get = client.get(f"/v1/redteam/runs/{run_id}", headers=other_tenant_headers)
    assert forbidden_get.status_code == 404

    other_list = client.get("/v1/redteam/runs", headers=other_tenant_headers)
    assert other_list.status_code == 200
    assert all(item["id"] != run_id for item in other_list.json()["items"])


def test_redteam_run_list_supports_target_filters(client, admin_headers, monkeypatch):
    _seed_compliant_assistant(monkeypatch)
    bootstrap = bootstrap_published_session(client, admin_headers, idem="rt-filter-gen")
    session_target = bootstrap["session_id"]
    case_target = bootstrap["case_id"]

    submit_session = client.post(
        "/v1/redteam/runs",
        headers={**admin_headers, "Idempotency-Key": "redteam-filter-session"},
        json={"target_type": "session", "target_id": session_target},
    )
    assert submit_session.status_code == 202
    _job_result(client, submit_session.json()["job_id"], admin_headers)

    submit_case = client.post(
        "/v1/redteam/runs",
        headers={**admin_headers, "Idempotency-Key": "redteam-filter-case"},
        json={"target_type": "case", "target_id": case_target},
    )
    assert submit_case.status_code == 202
    _job_result(client, submit_case.json()["job_id"], admin_headers)

    filtered = client.get(
        f"/v1/redteam/runs?target_type=session&target_id={session_target}",
        headers=admin_headers,
    )
    assert filtered.status_code == 200
    items = filtered.json()["items"]
    assert len(items) == 1
    assert items[0]["target_type"] == "session"
    assert items[0]["target_id"] == session_target
