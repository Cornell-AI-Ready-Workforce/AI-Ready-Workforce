from helpers import FIXTURE_GENERATE, valid_publish_payload

from app.services.jobs import process_jobs_until_empty
from bound_family import publish_bound


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def bootstrap_resources(client, admin_headers, reviewer_headers):
    pack = client.post(
        "/v1/business-context/packs",
        headers=admin_headers,
        json={
            "name": "Assessment Pack",
            "role_focus": "junior_data_analyst",
            "role_context": {
                "onet_soc_code": "15-2051.00",
                "business_unit": "Analytics",
                "tools": ["sql_workspace", "dashboard_workspace"],
            },
            "job_description": "Analyze growth funnel anomalies.",
            "core_task_description": "Investigate a funnel anomaly and prepare a short evidence-backed readout.",
            "materials_hints": [
                {"name": "funnel.csv", "hint": "funnel.csv"},
                {
                    "name": "dashboard_export.csv",
                    "hint": "dashboard_export.csv",
                },
            ],
            "examples": ["Investigate conversion drop by region."],
            "constraints": {
                "timebox_minutes": 45,
                "primary_block_id": "analysis_core",
            },
        },
    )
    assert pack.status_code == 201
    pack_id = pack.json()["id"]

    case = client.post(
        "/v1/cases",
        headers=admin_headers,
        json={
            "context_pack_id": pack_id,
            "title": "Weekly Funnel Drop",
            "scenario": "Activation conversion dropped 15% WoW.",
            "artifacts": [{"type": "csv", "name": "funnel.csv"}],
            "metrics": [],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace", "dashboard_workspace"],
        },
    )
    assert case.status_code == 201
    case_id = case.json()["id"]

    validated = client.post(f"/v1/cases/{case_id}/validate", headers=admin_headers)
    assert validated.status_code == 200

    generated = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "tenant-bootstrap-gen-1"},
        json=FIXTURE_GENERATE,
    )
    assert generated.status_code == 202
    task_family_id = _job_result(client, generated.json()["job_id"], admin_headers)[
        "task_family"
    ]["id"]

    review = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "ready"},
    )
    assert review.status_code == 200

    published = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert published.status_code == 200

    session = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={
            "task_family_id": task_family_id,
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": False, "retention_ttl_days": 30},
        },
    )
    assert session.status_code == 201

    return {
        "pack_id": pack_id,
        "case_id": case_id,
        "task_family_id": task_family_id,
        "session_id": session.json()["id"],
    }
