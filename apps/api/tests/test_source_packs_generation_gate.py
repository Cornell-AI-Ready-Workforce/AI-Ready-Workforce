import pytest

from app.services.jobs import process_jobs_until_empty
from helpers import FIXTURE_GENERATE


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _source_pack_payload(title: str = "Facilitator feedback source pack") -> dict:
    return {
        "title": title,
        "description": "Approved facilitator written-feedback examples for generated case construction.",
        "source_type": "facilitator_feedback",
        "materials": [
            {
                "id": "feedback-001",
                "title": "Feedback quality sample",
                "content": "Facilitator feedback should cite learner evidence, be specific, and include next steps.",
                "metadata": {"program": "tenant_training_program"},
            }
        ],
        "permissions": {"allowed_for_generation": True, "approved_by": "program_owner"},
        "retention_ttl_days": 30,
        "reviewer_note_visibility": "staff_only",
    }


def _facilitator_case_payload(source_pack_id: str | None = None) -> dict:
    payload = {
        "title": "Facilitator Written Feedback Review",
        "scenario": "Review a facilitator's written feedback and rewrite it with evidence-specific guidance.",
        "artifacts": [],
        "metrics": [],
        "allowed_tools": ["copilot"],
        "assessment_format": "facilitator_feedback",
        "simulator_tool_ids": ["copilot"],
        "simulator_block_ids": ["written_feedback_review"],
    }
    if source_pack_id is not None:
        payload["source_pack_id"] = source_pack_id
    return payload


def _analysis_case_payload(source_pack_id: str | None = None) -> dict:
    payload = {
        "title": "Mock Retention Investigation",
        "scenario": "Investigate a synthetic retention drop and write an executive recommendation.",
        "artifacts": [],
        "metrics": [],
        "simulator_block_ids": ["analysis_core"],
        "simulator_tool_ids": ["sql_workspace", "dashboard_workspace", "copilot"],
    }
    if source_pack_id is not None:
        payload["source_pack_id"] = source_pack_id
    return payload


@pytest.mark.parametrize("template_id,error_code", [
    ("tpl_not_registered", "assessment_template_not_found"),
    ("tpl_evidence_audit_v1", "fixture_template_not_found"),
])
def test_generation_rejects_unknown_template_before_submitting_job(client, admin_headers, template_id, error_code):
    from helpers import create_validated_case
    from app.repositories.store import store

    case = create_validated_case(client, "/v1/cases", headers=admin_headers, json=_analysis_case_payload())
    assert case.status_code == 201, case.text
    before = list(store.job_runs.values())
    response = client.post(f"/v1/cases/{case.json()['id']}/generate",
        headers={**admin_headers, "Idempotency-Key": "unknown-template-generation"},
        json={"mode": "fixture", "template_id": template_id})
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == f"{error_code}:{template_id}"
    assert list(store.job_runs.values()) == before


def test_analysis_generation_rejects_incomplete_synthetic_source_pack_governance(client, admin_headers):
    pack = client.post(
        "/v1/source-packs",
        headers=admin_headers,
        json={
            "title": "Incomplete synthetic data pack",
            "description": "Missing synthetic governance metadata.",
            "source_type": "mock_assessment_data",
            "materials": [
                {
                    "id": "dataset",
                    "title": "Synthetic dataset",
                    "content": "Mock rows for a retention investigation.",
                    "metadata": {"mock": True},
                }
            ],
            "permissions": {"allowed_for_generation": True, "synthetic_only": True},
            "retention_ttl_days": 90,
            "reviewer_note_visibility": "staff_only",
        },
    )
    assert pack.status_code == 201
    approved = client.post(
        f"/v1/source-packs/{pack.json()['id']}/approve",
        headers=admin_headers,
        json={"review_note": "Approved, but intentionally incomplete for generation gate coverage."},
    )
    assert approved.status_code == 200

    case = client.post("/v1/cases", headers=admin_headers, json=_analysis_case_payload(pack.json()["id"]))
    assert case.status_code == 201
    validated = client.post(f"/v1/cases/{case.json()['id']}/validate", headers=admin_headers)
    assert validated.status_code == 200

    generated = client.post(
        f"/v1/cases/{case.json()['id']}/generate",
        headers={**admin_headers, "Idempotency-Key": "analysis-source-incomplete-governance-1"},
        json=FIXTURE_GENERATE,
    )
    assert generated.status_code == 409
    assert "synthetic source pack governance metadata" in generated.json()["detail"].lower()


def test_generation_rejects_a_draft_source_pack(client, admin_headers):
    case = client.post("/v1/cases", headers=admin_headers, json=_facilitator_case_payload())
    assert case.status_code == 201
    case_id = case.json()["id"]

    validated = client.post(f"/v1/cases/{case_id}/validate", headers=admin_headers)
    assert validated.status_code == 200

    draft_pack = client.post("/v1/source-packs", headers=admin_headers, json=_source_pack_payload())
    assert draft_pack.status_code == 201
    draft_pack_id = draft_pack.json()["id"]

    updated = client.patch(
        f"/v1/cases/{case_id}",
        headers=admin_headers,
        json={"source_pack_id": draft_pack_id},
    )
    assert updated.status_code == 200
    validated = client.post(f"/v1/cases/{case_id}/validate", headers=admin_headers)
    assert validated.status_code == 200

    draft_block = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "source-pack-required-2"},
        json=FIXTURE_GENERATE,
    )
    assert draft_block.status_code == 409
    assert "source pack must be approved" in draft_block.json()["detail"].lower()


def test_approved_source_pack_generation_records_provenance(client, admin_headers):
    pack = client.post("/v1/source-packs", headers=admin_headers, json=_source_pack_payload())
    assert pack.status_code == 201
    pack_id = pack.json()["id"]

    approved = client.post(
        f"/v1/source-packs/{pack_id}/approve",
        headers=admin_headers,
        json={"review_note": "Program owner approved these source materials for internal testing."},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"

    case = client.post("/v1/cases", headers=admin_headers, json=_facilitator_case_payload(pack_id))
    assert case.status_code == 201
    case_id = case.json()["id"]

    validated = client.post(f"/v1/cases/{case_id}/validate", headers=admin_headers)
    assert validated.status_code == 200

    generated = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "source-pack-generate-1"},
        json=FIXTURE_GENERATE,
    )
    assert generated.status_code == 202
    job_id = generated.json()["job_id"]
    result = _job_result(client, job_id, admin_headers)

    diagnostics = result["task_family"]["generation_diagnostics"]
    assert diagnostics["source_pack_id"] == pack_id
    assert diagnostics["generation_job_id"] == job_id
    assert diagnostics["source_pack_status"] == "approved"
