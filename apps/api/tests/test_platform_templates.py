from app.services.generation import RUBRIC_EVIDENCE_SIGNAL_VOCABULARY
from app.services.platform_templates import get_assessment_template_detail


TEMPLATE_ID = "tpl_data_analyst_midlevel_retention"
ASSESSMENT_TEMPLATE_ID = "tpl_assessment_core_task"
ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID = "tpl_assessment_survey_signal_v1"
ASSESSMENT_SURVEY_SIGNAL_VISIBLE_FILES = {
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
}


def test_template_and_generation_vocabulary_exclude_retired_self_report_evidence(
    client,
    admin_headers,
):
    response = client.get("/v1/assessment-templates", headers=admin_headers)

    assert response.status_code == 200
    payload = response.json()
    event_types = {
        event["event_type"]
        for template in payload["templates"]
        for event in template["expected_evidence"]
    }
    widget_ids = {widget["id"] for widget in payload["widgets"]}

    assert "ai_output_verified" not in event_types
    assert "post_task_reflection_completed" not in event_types
    assert "post_task_reflection" not in widget_ids
    assert "ai_output_verified" not in RUBRIC_EVIDENCE_SIGNAL_VOCABULARY
    assert "post_task_reflection_completed" not in RUBRIC_EVIDENCE_SIGNAL_VOCABULARY


def test_assessment_core_task_template_detail_includes_seed_case_and_passes_harness(client, admin_headers):
    response = client.get(f"/v1/assessment-templates/{ASSESSMENT_TEMPLATE_ID}", headers=admin_headers)

    assert response.status_code == 200
    payload = response.json()

    assert payload["template"]["id"] == ASSESSMENT_TEMPLATE_ID
    assert payload["role_work_model"]["role_name"] == "Junior Data Analyst"
    assert payload["harness"]["id"] == "harness_assessment_core_task_v1"
    assert payload["seed_case"]["title"] == "Weekly Growth Review Readout"
    assert payload["seed_case"]["hidden_ground_truth"]["primary_driver"] == "new-user conversion quality"
    assert payload["seed_case"]["event_capture_enabled"] is True
    assert set(payload["seed_case"]["evidence_taxonomy_dimension_keys"]) == {
        "problem_framing",
        "planning_decomposition",
        "prompting_ai_collaboration",
        "production_quality",
        "proof_verification",
        "professional_judgment",
    }

    harness = client.post(
        f"/v1/assessment-templates/{ASSESSMENT_TEMPLATE_ID}/harness/validate",
        headers=admin_headers,
        json=payload["seed_case"],
    )

    assert harness.status_code == 200
    assert harness.json()["status"] == "passed"


def test_assessment_survey_signal_template_detail_includes_seed_case_and_passes_harness(client, admin_headers):
    response = client.get(f"/v1/assessment-templates/{ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID}", headers=admin_headers)

    assert response.status_code == 200
    payload = response.json()

    assert payload["template"]["id"] == ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID
    assert payload["role_work_model"]["role_name"] == "Junior Data Analyst"
    assert payload["harness"]["id"] == "harness_assessment_survey_signal_v1"
    assert payload["seed_case"]["title"] == "Customer Survey Signal or Data Noise?"
    assert payload["seed_case"]["hidden_ground_truth"]["primary_driver"] == "Germany / ISO-DE / Batch B"
    assert payload["seed_case"]["event_capture_enabled"] is True
    source_artifacts = {artifact["title"]: artifact for artifact in payload["seed_case"]["source_artifacts"]}
    assert set(source_artifacts) == ASSESSMENT_SURVEY_SIGNAL_VISIBLE_FILES
    assert source_artifacts["01_survey_responses_values.csv"]["metadata"]["rows"] == 1360
    assert source_artifacts["01_survey_responses_values.csv"]["metadata"]["unique_response_ids"] == 1272
    assert source_artifacts["02_survey_responses_labels.csv"]["metadata"]["normalization_issues"] == [
        "Deutschland",
        "Batch-B",
    ]
    assert source_artifacts["04_open_comments.csv"]["metadata"]["rows"] == 440
    assert source_artifacts["05_support_tickets_returns.csv"]["metadata"]["rows"] == 280
    assert source_artifacts["07_dashboard_export.csv"]["metadata"]["provenance"] == "Vendor export v1"

    harness = client.post(
        f"/v1/assessment-templates/{ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID}/harness/validate",
        headers=admin_headers,
        json=payload["seed_case"],
    )

    assert harness.status_code == 200
    assert harness.json()["status"] == "passed"


def test_data_analyst_template_detail_includes_seed_case_and_governed_harness(client, admin_headers):
    response = client.get(f"/v1/assessment-templates/{TEMPLATE_ID}", headers=admin_headers)

    assert response.status_code == 200
    payload = response.json()

    assert payload["template"]["id"] == TEMPLATE_ID
    assert payload["role_work_model"]["role_name"] == "Data Analyst"
    assert payload["harness"]["id"] == "harness_data_analyst_midlevel_retention_v1"
    assert payload["seed_case"]["title"] == "Retention Drop Investigation"
    assert payload["seed_case"]["hidden_ground_truth"]["primary_driver"] == "enterprise onboarding lag"
    assert payload["seed_case"]["event_capture_enabled"] is True
    assert {dimension["key"] for dimension in payload["template"]["evidence_taxonomy"]} == {
        "problem_framing",
        "planning_decomposition",
        "prompting_ai_collaboration",
        "production_quality",
        "proof_verification",
        "professional_judgment",
    }
    assert {item["dimension_key"] for item in payload["template"]["evidence_coverage"]} == {
        "problem_framing",
        "planning_decomposition",
        "prompting_ai_collaboration",
        "production_quality",
        "proof_verification",
        "professional_judgment",
    }
    assert set(payload["seed_case"]["evidence_taxonomy_dimension_keys"]) == {
        "problem_framing",
        "planning_decomposition",
        "prompting_ai_collaboration",
        "production_quality",
        "proof_verification",
        "professional_judgment",
    }
    prompt_event = next(
        event for event in payload["template"]["expected_evidence"] if event["event_type"] == "ai_prompt_sent"
    )
    assert prompt_event["evidence_taxonomy_dimension_keys"] == ["prompting_ai_collaboration"]

    review_form = payload["review_form"]
    assert review_form is not None
    assert review_form["template_id"] == TEMPLATE_ID
    # Reviewer prompts cover the role rubric dimensions, not just 6P keys.
    assert {
        "analytical_correctness",
        "data_evidence_use",
        "sql_query_fluency",
        "business_judgment",
        "uncertainty_handling",
        "communication_clarity",
        "task_judgment",
        "output_verification",
        "accountable_use",
    }.issubset(set(review_form["rubric_dimension_prompts"].keys()))
    # Anchor links point at all three calibration tiers.
    assert any("strong.json" in link for link in review_form["anchor_links"])
    assert any("borderline.json" in link for link in review_form["anchor_links"])
    assert any("weak.json" in link for link in review_form["anchor_links"])
    assert review_form["calibration_questions_used"]


def test_harness_reports_actionable_failures_for_incomplete_case(client, admin_headers):
    detail = get_assessment_template_detail(TEMPLATE_ID)
    incomplete = detail.seed_case.model_copy(
        update={
            "source_artifacts": [],
            "hidden_ground_truth": {},
            "weak_response_example": None,
            "event_capture_enabled": False,
            "reviewer_calibration_examples": [],
            "evidence_taxonomy_dimension_keys": [],
        }
    )

    response = client.post(
        f"/v1/assessment-templates/{TEMPLATE_ID}/harness/validate",
        headers=admin_headers,
        json=incomplete.model_dump(mode="json"),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "failed"
    failed = {check["key"]: check for check in payload["checks"] if check["status"] == "failed"}
    assert failed["source_artifacts_present"]["action"] == "Attach at least one source artifact or dataset to ground the case."
    assert failed["hidden_ground_truth_configured"]["action"] == "Configure hidden ground truth before publishing this template case."
    assert failed["sample_weak_response_exists"]["action"] == "Add a weak sample response for reviewer calibration."
    assert (
        failed["six_p_evidence_coverage"]["action"]
        == "Map required 6P evidence dimensions to observable events before publishing."
    )
    assert failed["event_capture_enabled"]["action"] == "Enable candidate process-event capture before publishing."
    assert failed["reviewer_calibration_available"]["action"] == "Add reviewer calibration examples before publishing."


def test_harness_rejects_template_mismatch(client, admin_headers):
    detail = get_assessment_template_detail(TEMPLATE_ID)
    mismatched = detail.seed_case.model_copy(update={"template_id": "tpl_customer_support_ticket_triage"})

    response = client.post(
        f"/v1/assessment-templates/{TEMPLATE_ID}/harness/validate",
        headers=admin_headers,
        json=mismatched.model_dump(mode="json"),
    )

    assert response.status_code == 409
    assert "does not match route template" in response.json()["detail"]
