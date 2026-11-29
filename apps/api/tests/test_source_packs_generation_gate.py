import pytest

from app.providers import ProviderOutput
from app.schemas.cases import CaseSpec
from app.services.generation import generate_from_case
from app.services.jobs import process_jobs_until_empty
from bound_family import publish_bound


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


def test_live_generation_blocks_candidate_prompt_hidden_answer_leakage(monkeypatch):
    import json as _json

    _clean_briefs = [
        "Reconcile the totals in the dataset against the dashboard summary and note which rows explain the gap.",
        "Trace one mismatched record through the sql workspace and document each transformation you reproduce.",
        "Rank the largest discrepancies by revenue impact and justify the ordering with reproducible figures.",
        "Draft a short memo describing what the current evidence does and does not support for the executive.",
        "Identify which segment filters change the retention picture and verify each in the dashboard workspace.",
    ]

    class LeakyCodesignProvider:
        def generate_variant(self, prompt: str, *, context=None) -> ProviderOutput:
            variants = [
                {
                    "prompt": brief
                    + (
                        " Hidden scoring truth: the primary driver is enterprise onboarding lag."
                        if idx == 2
                        else ""
                    ),
                    "skill": "sql",
                    "difficulty_level": "intermediate",
                    "estimated_minutes": 15,
                }
                for idx, brief in enumerate(_clean_briefs)
            ]
            return ProviderOutput(
                content=_json.dumps({"variants": variants}),
                model="fake",
                provider="fake",
                latency_ms=1,
            )

    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_kwargs: LeakyCodesignProvider())

    case = CaseSpec(
        tenant_id="tenant_a",
        title="Mock Retention Investigation",
        scenario="Investigate a synthetic retention drop and write an executive recommendation.",
        artifacts=[{"type": "dataset", "name": "retention_events"}],
        metrics=[],
        simulator_block_ids=["analysis_core"],
        simulator_tool_ids=["sql_workspace", "dashboard_workspace", "copilot"],
    )

    with pytest.raises(ValueError, match="candidate_prompt_leakage_detected"):
        generate_from_case(case, variant_count=5)


def test_create_mock_data_analyst_source_pack_and_approve(client, admin_headers):
    response = client.post(
        "/v1/source-packs/mock",
        headers=admin_headers,
        json={
            "template_id": "tpl_data_analyst_midlevel_retention",
            "preset_id": "retention_drop",
            "company_context": "Synthetic B2B SaaS onboarding team",
            "stakeholder_request": "Find why 30-day retention dropped in the mock cohort.",
            "metric": "30-day retention",
            "business_constraint": "Do not recommend collecting real customer data.",
            "difficulty": "mid_level",
        },
    )

    assert response.status_code == 201
    payload = response.json()
    assert payload["source_type"] == "mock_assessment_data"
    assert payload["status"] == "draft"
    assert payload["permissions"]["allowed_for_generation"] is True
    assert payload["permissions"]["synthetic_only"] is True
    assert payload["permissions"]["source_pack_owner"] == "AI-Ready Workforce synthetic assessment program"
    assert payload["permissions"]["source_pack_version"] == "data-analyst-retention-v1"
    assert payload["permissions"]["allowed_ai_policy"] == "Built-in assessment assistant only; external AI prohibited."
    assert "Do not infer causes without segment-level data checks." in payload["permissions"]["prohibited_assumptions"]
    assert "Aggregate retention decline masks enterprise onboarding lag." in payload["permissions"]["known_failure_cases"]
    assert payload["permissions"]["generation_notes"]
    assert "redaction_policy" not in payload
    material_ids = {material["id"] for material in payload["materials"]}
    assert {
        "stakeholder_brief",
        "data_dictionary",
        "mock_dataset_profile",
        "hidden_ground_truth",
        "ai_use_policy",
        "known_failure_cases",
        "calibration_examples",
    }.issubset(material_ids)

    approved = client.post(
        f"/v1/source-packs/{payload['id']}/approve",
        headers=admin_headers,
        json={"review_note": "Approved synthetic materials for internal assessment testing."},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"


def test_synthetic_data_analyst_pack_carries_calibration_anchors(client, admin_headers):
    response = client.post(
        "/v1/source-packs/mock",
        headers=admin_headers,
        json={
            "template_id": "tpl_data_analyst_midlevel_retention",
            "preset_id": "retention_drop",
        },
    )
    assert response.status_code == 201
    anchors = response.json()["permissions"].get("calibration_anchors")
    assert isinstance(anchors, list)
    tiers = {anchor["tier"] for anchor in anchors}
    assert tiers == {"strong", "borderline", "weak"}
    for anchor in anchors:
        assert anchor["template_id"] == "tpl_data_analyst_midlevel_retention"
        assert anchor["anchor_id"]
        assert anchor["expected_role_scores"]
        assert anchor["expected_6p_evidence"]
        assert anchor["calibration_questions"]
        # Placeholder anchors must never make it into a synthetic pack.
        assert anchor.get("status") != "todo"


def test_synthetic_evidence_audit_pack_carries_calibration_anchors(client, admin_headers):
    response = client.post(
        "/v1/source-packs/mock",
        headers=admin_headers,
        json={
            "template_id": "tpl_evidence_audit_v1",
            "preset_id": "adoption_audit",
        },
    )
    assert response.status_code == 201
    payload = response.json()
    assert payload["source_type"] == "mock_assessment_data"
    assert payload["permissions"]["source_pack_version"] == "evidence-audit-v1"
    material_ids = {material["id"] for material in payload["materials"]}
    assert {
        "source_table",
        "ai_memo",
        "reporting_policy",
        "hidden_ground_truth",
        "ai_use_policy",
        "known_failure_cases",
        "calibration_examples",
    }.issubset(material_ids)
    anchors = payload["permissions"].get("calibration_anchors")
    assert isinstance(anchors, list)
    tiers = {anchor["tier"] for anchor in anchors}
    assert tiers == {"strong", "borderline", "weak"}
    for anchor in anchors:
        assert anchor["template_id"] == "tpl_evidence_audit_v1"
        assert anchor["anchor_id"]


def test_evidence_audit_generation_publishes_and_launches(client, admin_headers, reviewer_headers):
    from helpers import create_validated_case, valid_publish_payload

    pack = client.post("/v1/source-packs/mock", headers=admin_headers,
        json={"template_id": "tpl_evidence_audit_v1", "preset_id": "adoption_audit"})
    assert pack.status_code == 201, pack.text
    assert {material["id"] for material in pack.json()["materials"]
        if material["metadata"].get("candidate_visible")} == {
            "source_table", "ai_memo", "reporting_policy", "ai_use_policy",
        }
    pack_id = pack.json()["id"]
    approved = client.post(f"/v1/source-packs/{pack_id}/approve", headers=admin_headers,
        json={"review_note": "Approved evidence-audit launch regression."})
    assert approved.status_code == 200, approved.text
    case = create_validated_case(client, "/v1/cases", headers=admin_headers,
        json=_analysis_case_payload(pack_id))
    assert case.status_code == 201, case.text
    generated = client.post(f"/v1/cases/{case.json()['id']}/generate",
        headers={**admin_headers, "Idempotency-Key": "evidence-audit-launch"},
        json={"mode": "live", "template_id": "tpl_evidence_audit_v1"})
    assert generated.status_code == 202, generated.text
    family = _job_result(client, generated.json()["job_id"], admin_headers)["task_family"]
    assert family["generation_diagnostics"]["template_id"] == "tpl_evidence_audit_v1"
    review = client.post(f"/v1/task-families/{family['id']}/review", headers=reviewer_headers,
        json={"decision": "approve"})
    assert review.status_code == 200, review.text
    publish = publish_bound(client, family['id'], headers=reviewer_headers,
        json=valid_publish_payload())
    assert publish.status_code == 200, publish.text
    preview = client.post(f"/v1/task-families/{family['id']}/preview-session", headers=admin_headers)
    assert preview.status_code == 201, preview.text


@pytest.mark.parametrize("mode,template_id,error_code", [
    ("live", "tpl_not_registered", "assessment_template_not_found"),
    ("fixture", "tpl_not_registered", "assessment_template_not_found"),
    ("fixture", "tpl_evidence_audit_v1", "fixture_template_not_found"),
])
def test_generation_rejects_unknown_template_before_submitting_job(client, admin_headers, mode, template_id, error_code):
    from helpers import create_validated_case
    from app.repositories.store import store

    case = create_validated_case(client, "/v1/cases", headers=admin_headers, json=_analysis_case_payload())
    assert case.status_code == 201, case.text
    before = list(store.job_runs.values())
    response = client.post(f"/v1/cases/{case.json()['id']}/generate",
        headers={**admin_headers, "Idempotency-Key": "unknown-template-generation"},
        json={"mode": mode, "template_id": template_id})
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == f"{error_code}:{template_id}"
    assert list(store.job_runs.values()) == before


def test_create_mock_assessment_core_task_source_pack_and_approve(client, admin_headers):
    response = client.post(
        "/v1/source-packs/mock",
        headers=admin_headers,
        json={
            "template_id": "tpl_assessment_core_task",
            "preset_id": "weekly_growth_review",
            "company_context": "Synthetic growth analytics team",
            "stakeholder_request": "Prepare a core-task weekly growth readout for a supervisor.",
            "metric": "new-user conversion quality",
            "business_constraint": "Use only generated synthetic demo data.",
            "difficulty": "entry_level",
        },
    )

    assert response.status_code == 201
    payload = response.json()
    assert payload["source_type"] == "mock_assessment_data"
    assert payload["status"] == "draft"
    assert payload["permissions"]["allowed_for_generation"] is True
    assert payload["permissions"]["synthetic_only"] is True
    assert payload["permissions"]["template_id"] == "tpl_assessment_core_task"
    assert payload["permissions"]["source_pack_version"] == "assessment-core-task-v1"
    assert payload["permissions"]["allowed_ai_policy"] == "Built-in assistant allowed for bounded support; verification must be recorded."
    assert "Do not use the broken snapshot after data defects are detected." in payload["permissions"]["prohibited_assumptions"]
    assert "Candidate uses the broken snapshot and misses duplicate rows." in payload["permissions"]["known_failure_cases"]
    assert payload["retention_ttl_days"] == 90
    material_ids = {material["id"] for material in payload["materials"]}
    assert {
        "stakeholder_brief",
        "broken_snapshot_profile",
        "corrected_extract_profile",
        "data_dictionary",
        "hidden_ground_truth",
        "ai_use_policy",
        "known_failure_cases",
        "calibration_examples",
    }.issubset(material_ids)

    approved = client.post(
        f"/v1/source-packs/{payload['id']}/approve",
        headers=admin_headers,
        json={"review_note": "Approved synthetic assessment materials for internal assessment testing."},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"


def test_create_mock_assessment_survey_signal_source_pack(client, admin_headers):
    response = client.post(
        "/v1/source-packs/mock",
        headers=admin_headers,
        json={
            "template_id": "tpl_assessment_survey_signal_v1",
            "preset_id": "keyboard_survey_signal",
            "company_context": "Synthetic keyboard manufacturer customer insights team",
            "stakeholder_request": "Determine whether sticky-key complaints require pausing an international launch.",
            "metric": "survey satisfaction and verified hardware issue rate",
            "business_constraint": "Use only generated synthetic demo data.",
            "difficulty": "entry_level",
        },
    )

    assert response.status_code == 201
    payload = response.json()
    assert payload["source_type"] == "mock_assessment_data"
    assert payload["status"] == "draft"
    assert payload["permissions"]["template_id"] == "tpl_assessment_survey_signal_v1"
    assert payload["permissions"]["source_pack_version"] == "assessment-survey-signal-v1"
    assert payload["permissions"]["source_pack_variant_role"] == "second_act"
    assert "synthetic_generator" not in payload["permissions"]
    assert payload["permissions"]["target_metrics"]["raw_rows"] == 1360
    assert payload["permissions"]["target_metrics"]["unique_valid_respondents"] == 1240
    assert payload["permissions"]["target_metrics"]["duplicate_rows"] == 88
    assert payload["permissions"]["target_metrics"]["empty_response_rows"] == 18
    assert payload["permissions"]["target_metrics"]["test_response_rows"] == 14
    assert payload["permissions"]["candidate_visible_files"] == [
        "00_case_brief.md",
        "01_survey_responses_values.csv",
        "02_survey_responses_labels.csv",
        "03_survey_questions_codebook.pdf",
        "04_open_comments.csv",
        "05_support_tickets_returns.csv",
        "06_market_launch_notes.md",
        "07_dashboard_export.csv",
        "08_survey_questionnaire.pdf",
        "09_exec_memo_template.md",
        "10_customer_update_template.md",
    ]
    assert payload["permissions"]["hidden_files"] == [
        "open_comments_truth_hidden.csv",
        "survey_signal_answer_key.json",
    ]
    assert "Do not treat every Sticky Keys mention as a hardware defect." in payload["permissions"]["prohibited_assumptions"]
    assert "Candidate recommends pausing the full international campaign from keyword counts." in payload["permissions"]["known_failure_cases"]

    material_ids = {material["id"] for material in payload["materials"]}
    assert {
        "case_brief",
        "candidate_visible_file_manifest",
        "survey_values_profile",
        "survey_labels_profile",
        "codebook_profile",
        "open_comments_profile",
        "support_returns_profile",
        "dashboard_export_profile",
        "market_launch_notes",
        "hidden_ground_truth",
        "ai_use_policy",
        "known_failure_cases",
        "calibration_examples",
    }.issubset(material_ids)


def test_mock_endpoint_rejects_unknown_template(client, admin_headers):
    response = client.post(
        "/v1/source-packs/mock",
        headers=admin_headers,
        json={
            "template_id": "tpl_does_not_exist",
            "preset_id": "noop",
        },
    )
    assert response.status_code == 400
    assert "Unsupported mock source template" in response.json()["detail"]


def test_employer_case_detail_exposes_source_pack_state(client, admin_headers):
    pack = client.post(
        "/v1/source-packs/mock",
        headers=admin_headers,
        json={
            "template_id": "tpl_data_analyst_midlevel_retention",
            "preset_id": "retention_drop",
        },
    )
    assert pack.status_code == 201
    pack_id = pack.json()["id"]
    approved = client.post(
        f"/v1/source-packs/{pack_id}/approve",
        headers=admin_headers,
        json={"review_note": "Synthetic pack approved."},
    )
    assert approved.status_code == 200

    case = client.post("/v1/cases", headers=admin_headers, json=_analysis_case_payload(pack_id))
    assert case.status_code == 201

    detail = client.get(f"/v1/employer/cases/{case.json()['id']}", headers=admin_headers)

    assert detail.status_code == 200
    assert detail.json()["source_pack"]["id"] == pack_id
    assert detail.json()["source_pack"]["status"] == "approved"
    assert detail.json()["source_pack"]["source_type"] == "mock_assessment_data"


def test_analysis_live_generation_requires_source_grounding(client, admin_headers):
    case = client.post("/v1/cases", headers=admin_headers, json=_analysis_case_payload())
    assert case.status_code == 201
    case_id = case.json()["id"]

    validated = client.post(f"/v1/cases/{case_id}/validate", headers=admin_headers)
    assert validated.status_code == 200

    missing_source = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "analysis-source-required-1"},
    )
    assert missing_source.status_code == 409
    assert "source grounding" in missing_source.json()["detail"].lower()

    pack = client.post(
        "/v1/source-packs/mock",
        headers=admin_headers,
        json={
            "template_id": "tpl_data_analyst_midlevel_retention",
            "preset_id": "retention_drop",
            "company_context": "Synthetic product analytics team",
            "stakeholder_request": "Explain the mock retention drop.",
            "metric": "30-day retention",
            "business_constraint": "Use only generated synthetic data.",
            "difficulty": "mid_level",
        },
    )
    assert pack.status_code == 201
    pack_id = pack.json()["id"]
    approved = client.post(
        f"/v1/source-packs/{pack_id}/approve",
        headers=admin_headers,
        json={"review_note": "Synthetic pack approved."},
    )
    assert approved.status_code == 200

    updated = client.patch(f"/v1/cases/{case_id}", headers=admin_headers, json={"source_pack_id": pack_id})
    assert updated.status_code == 200
    validated = client.post(f"/v1/cases/{case_id}/validate", headers=admin_headers)
    assert validated.status_code == 200

    generated = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "analysis-source-required-2"},
    )
    assert generated.status_code == 202
    result = _job_result(client, generated.json()["job_id"], admin_headers)
    diagnostics = result["task_family"]["generation_diagnostics"]
    assert diagnostics["source_pack_id"] == pack_id
    assert diagnostics["source_pack_status"] == "approved"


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
    )
    assert generated.status_code == 409
    assert "synthetic source pack governance metadata" in generated.json()["detail"].lower()


def test_facilitator_generation_requires_approved_source_pack(client, admin_headers):
    case = client.post("/v1/cases", headers=admin_headers, json=_facilitator_case_payload())
    assert case.status_code == 201
    case_id = case.json()["id"]

    validated = client.post(f"/v1/cases/{case_id}/validate", headers=admin_headers)
    assert validated.status_code == 200

    missing_pack = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "source-pack-required-1"},
    )
    assert missing_pack.status_code == 409
    assert "approved source pack" in missing_pack.json()["detail"].lower()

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
    )
    assert generated.status_code == 202
    job_id = generated.json()["job_id"]
    result = _job_result(client, job_id, admin_headers)

    diagnostics = result["task_family"]["generation_diagnostics"]
    assert diagnostics["source_pack_id"] == pack_id
    assert diagnostics["generation_job_id"] == job_id
    assert diagnostics["source_pack_status"] == "approved"
