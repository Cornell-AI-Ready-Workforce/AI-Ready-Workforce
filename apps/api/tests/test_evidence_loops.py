from uuid import UUID, uuid4

from helpers import (
    FIXTURE_GENERATE,
    append_test_scoring_events,
    create_validated_case,
    valid_publish_payload,
)

from app.services.jobs import process_jobs_until_empty
from app.repositories.runtime import case_repository
from app.services.task_quality import MIN_GROUNDING_COVERAGE_SCORE
from bound_family import publish_bound
from stored_steps import store_steps_score


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _create_published_task_family(client, admin_headers, reviewer_headers):
    case_res = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Evidence Loop Case",
            "scenario": "Investigate conversion drop and propose mitigations.",
            "artifacts": [{"type": "csv", "name": "query_history.csv"}],
            "metrics": [],
            "allowed_tools": ["sql_workspace", "dashboard_workspace", "copilot"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace", "dashboard_workspace", "copilot"],
        },
    )
    assert case_res.status_code == 201
    case_id = case_res.json()["id"]

    generate = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "evidence-loops-generate-1"},
        json=FIXTURE_GENERATE,
    )
    assert generate.status_code == 202
    generated = _job_result(client, generate.json()["job_id"], admin_headers)
    task_family_id = generated["task_family"]["id"]
    assert "generation_diagnostics" in generated["task_family"]
    assert "diversity_passed" in generated["task_family"]["generation_diagnostics"]
    assert (
        generated["task_family"]["generation_diagnostics"]["grounding_coverage_score"]
        >= MIN_GROUNDING_COVERAGE_SCORE
    )

    review = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "quality approved"},
    )
    assert review.status_code == 200
    publish = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(approver_note="publish"),
    )
    assert publish.status_code == 200, publish.text
    return task_family_id


def _create_session(
    client,
    admin_headers,
    reviewer_headers,
    candidate_headers,
    *,
    submit: bool,
):
    task_family_id = _create_published_task_family(client, admin_headers, reviewer_headers)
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
    session_id = session.json()["id"]

    append_test_scoring_events(
        session_id,
        [
            {
                "event_type": "assistant_message",
                "payload": {
                    "allowed": True,
                    "message": "Help me check this result.",
                    "reply": "Verify it against the source data.",
                },
            }
        ],
        producer="assistant",
    )
    append_test_scoring_events(
        session_id,
        [{"event_type": "verification_step_completed", "payload": {}}],
        producer="execution_runtime",
    )
    if submit:
        submit_response = client.post(
            f"/v1/sessions/{session_id}/submit",
            headers=candidate_headers,
            json={"final_response": "Escalate with caveats and validation plan."},
        )
        assert submit_response.status_code == 200
    return session_id, task_family_id


def _create_scored_session(client, admin_headers, reviewer_headers, candidate_headers):
    session_id, _ = _create_session(
        client,
        admin_headers,
        reviewer_headers,
        candidate_headers,
        submit=True,
    )
    store_steps_score(session_id)
    return session_id


def test_task_family_quality_evaluate_and_get(client, admin_headers, reviewer_headers, candidate_headers):
    task_family_id = _create_published_task_family(client, admin_headers, reviewer_headers)

    forbidden = client.post(f"/v1/task-families/{task_family_id}/quality/evaluate", headers=candidate_headers)
    assert forbidden.status_code == 403

    evaluate = client.post(
        f"/v1/task-families/{task_family_id}/quality/evaluate",
        headers={**reviewer_headers, "Idempotency-Key": "quality-evaluate-1"},
    )
    assert evaluate.status_code == 202
    payload = _job_result(client, evaluate.json()["job_id"], reviewer_headers)
    assert payload["task_family_id"] == task_family_id
    assert payload["variant_count"] >= 3
    assert "quality_score" in payload
    assert payload["rubric_leakage_detected"] is False
    assert "diversity_fail_reason" in payload
    assert "leakage_rule_hits" in payload
    assert "grounding_coverage_score" in payload

    fetched = client.get(f"/v1/task-families/{task_family_id}/quality", headers=reviewer_headers)
    assert fetched.status_code == 200
    assert fetched.json()["quality_score"] == payload["quality_score"]

    audit_logs = client.get("/v1/audit-logs?action=evaluate_quality", headers=admin_headers)
    assert audit_logs.status_code == 200
    entries = [item for item in audit_logs.json()["items"] if item["resource_id"] == task_family_id]
    assert entries
    metadata = entries[-1]["metadata"]
    assert metadata["quality_score"] == payload["quality_score"]
    assert metadata["quality_gate_status"] == "passed"
    assert metadata["variant_count"] == payload["variant_count"]
    assert metadata["diversity_score"] == payload["diversity_score"]
    assert metadata["diversity_passed"] is True
    assert metadata["rubric_leakage_detected"] is False
    assert metadata["leakage_rule_hits"] == []
    assert metadata["grounding_coverage_score"] == payload["grounding_coverage_score"]
    assert metadata["grounding_passed"] is True


def test_guidance_mode_feedback_and_context_trace(client, admin_headers, reviewer_headers, candidate_headers):
    session_id, _ = _create_session(
        client,
        admin_headers,
        reviewer_headers,
        candidate_headers,
        submit=False,
    )

    mode = client.post(
        f"/v1/sessions/{session_id}/mode",
        headers=reviewer_headers,
        json={"mode": "practice"},
    )
    assert mode.status_code == 200
    assert mode.json()["policy"]["assistant_mode"] == "practice"

    assistant = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "Can you remind me what to verify before escalating?"},
    )
    assert assistant.status_code == 200
    assert assistant.json()["policy_version"] is not None

    feedback = client.post(
        f"/v1/sessions/{session_id}/assistant/feedback",
        headers=candidate_headers,
        json={"helpful": True, "confusion_tags": ["verification_steps"]},
    )
    assert feedback.status_code == 201
    assert feedback.json()["helpful"] is True

    traces = client.get(f"/v1/context/injection-traces/{session_id}", headers=reviewer_headers)
    assert traces.status_code == 200
    items = traces.json()["items"]
    assert len(items) >= 1
    assert items[0]["session_id"] == session_id
    assert "task_rubric" in items[0]["precedence_order"]


def test_report_interpretation_view_keeps_score_stable(client, admin_headers, reviewer_headers, candidate_headers):
    session_id = _create_scored_session(client, admin_headers, reviewer_headers, candidate_headers)

    baseline_report = client.get(f"/v1/reports/{session_id}", headers=reviewer_headers)
    assert baseline_report.status_code == 200
    baseline_score = baseline_report.json()["score_result"]["overall_score"]
    baseline_dimension_score = baseline_report.json()["score_result"]["dimension_scores"]["diligence"]

    interpret = client.post(
        f"/v1/reports/{session_id}/interpret",
        headers={**reviewer_headers, "Idempotency-Key": "interpretation-generate-1"},
        json={
            "focus_dimensions": ["Diligence"],
            "include_sensitivity": True,
            "weight_overrides": {"Diligence": 1.2, "Description": 0.8},
        },
    )
    assert interpret.status_code == 202
    payload = _job_result(client, interpret.json()["job_id"], reviewer_headers)
    assert payload["session_id"] == session_id
    assert payload["scoring_version_lock"]["scorer_version"] == "3e601a4d0"
    assert payload["include_sensitivity"] is True
    assert payload["focus_dimensions"] == ["diligence"]
    assert payload["weight_overrides"] == {"diligence": 1.2, "description": 0.8}
    assert payload["breakdown"]["dimension_scores"] == {"diligence": baseline_dimension_score}
    assert payload["breakdown"]["sensitivity_analysis"]["weighted_dimensions"] == {
        "diligence": round(baseline_dimension_score * 1.2, 3)
    }

    view_id = payload["view_id"]
    read_view = client.get(f"/v1/reports/{session_id}/interpretations/{view_id}", headers=reviewer_headers)
    assert read_view.status_code == 200
    assert read_view.json()["view_id"] == view_id

    report_after = client.get(f"/v1/reports/{session_id}", headers=reviewer_headers)
    assert report_after.status_code == 200
    assert report_after.json()["score_result"]["overall_score"] == baseline_score
    assert "confidence" not in report_after.json()["score_result"]

    unknown = client.post(
        f"/v1/reports/{session_id}/interpret",
        headers={**reviewer_headers, "Idempotency-Key": "interpretation-unknown-dimension"},
        json={"focus_dimensions": ["Dilligence"], "include_sensitivity": True},
    )
    assert unknown.status_code == 202
    process_jobs_until_empty()
    failed = client.get(
        f"/v1/jobs/{unknown.json()['job_id']}/result",
        headers=reviewer_headers,
    )
    assert failed.status_code == 200
    failed_payload = failed.json()
    assert failed_payload["status"] == "failed_permanent"
    assert failed_payload["result"]["error_code"] == "validation_error"
    assert failed_payload["result"]["error_detail"] == "interpretation_dimension_unknown_or_ambiguous; error_class=StreamSliceError"


def test_fairness_smoke_runs_create_and_get(client, admin_headers, reviewer_headers, candidate_headers):
    session_id = _create_scored_session(client, admin_headers, reviewer_headers, candidate_headers)

    forbidden = client.post("/v1/fairness/smoke-runs", headers=reviewer_headers, json={"scope": "tenant_recent"})
    assert forbidden.status_code == 403

    missing_target = client.post(
        "/v1/fairness/smoke-runs",
        headers={**admin_headers, "Idempotency-Key": "fairness-run-missing-target"},
        json={"scope": "target_session", "target_session_id": str(uuid4())},
    )
    assert missing_target.status_code == 202
    missing_payload = _job_result(client, missing_target.json()["job_id"], admin_headers)
    assert missing_payload["summary"]["sample_size"] == 0
    assert missing_payload["summary"]["cohort_readiness"]["four_fifths_rule_status"] == "not_run_no_group_data"

    created = client.post(
        "/v1/fairness/smoke-runs",
        headers={**admin_headers, "Idempotency-Key": "fairness-run-1"},
        json={"scope": "target_session", "target_session_id": session_id},
    )
    assert created.status_code == 202
    payload = _job_result(client, created.json()["job_id"], admin_headers)
    assert payload["status"] == "completed"
    assert payload["scope"] == "target_session"
    summary = payload["summary"]
    assert summary["sample_size"] == 1
    assert summary["scope_applied"]["target_session_id"] == session_id
    assert summary["fairness_claim_allowed"] is False
    assert summary["cohort_readiness"]["minimum_sample_size"] == 8
    assert summary["cohort_readiness"]["meets_minimum"] is False
    assert summary["group_metrics"]["overall"]["sample_size"] == 1
    assert "mean_score" in summary["group_metrics"]["overall"]
    assert "needs_human_review_rate" in summary["group_metrics"]["overall"]
    assert "mean_confidence" not in summary["group_metrics"]["overall"]
    assert "below_review_threshold_rate" not in summary["group_metrics"]["overall"]
    assert "score_distribution" not in summary

    run_id = payload["id"]
    fetched = client.get(f"/v1/fairness/smoke-runs/{run_id}", headers=admin_headers)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == run_id


def test_a_staff_preview_score_stays_out_of_the_fairness_run(client, admin_headers, reviewer_headers, candidate_headers):
    from app.db.session import SessionLocal
    from app.models.sessions import SessionModel

    session_id = _create_scored_session(client, admin_headers, reviewer_headers, candidate_headers)
    for preview, expected in ((True, 0), (False, 1)):
        with SessionLocal.begin() as db:
            db.get(SessionModel, session_id).is_preview = preview
        for scope, body in (("target", {"scope": "target_session", "target_session_id": session_id}),
                            ("tenant", {"scope": "tenant_recent"})):
            created = client.post(
                "/v1/fairness/smoke-runs",
                headers={**admin_headers, "Idempotency-Key": f"fairness-preview-{preview}-{scope}"},
                json=body,
            )
            assert created.status_code == 202
            payload = _job_result(client, created.json()["job_id"], admin_headers)
            assert payload["summary"]["sample_size"] == expected
            assert (session_id in payload["evidence_refs"]["analyzed_session_ids"]) is (expected == 1)


def test_fairness_smoke_rejects_malformed_score_observations(
    client,
    admin_headers,
    reviewer_headers,
    candidate_headers,
) -> None:
    session_id = _create_scored_session(
        client,
        admin_headers,
        reviewer_headers,
        candidate_headers,
    )
    from app.db.session import SessionLocal
    from app.models.entities import ScoreResultModel
    from sqlalchemy import select

    for suffix, score in (("missing-score", None), ("invalid-score", 1.7)):
        with SessionLocal.begin() as db:
            db.scalar(select(ScoreResultModel).where(ScoreResultModel.session_id == session_id)).overall_score = score
        created = client.post(
            "/v1/fairness/smoke-runs",
            headers={
                **admin_headers,
                "Idempotency-Key": f"fairness-{suffix}",
            },
            json={"scope": "target_session", "target_session_id": session_id},
        )
        assert created.status_code == 202
        process_jobs_until_empty()

        result = client.get(
            f"/v1/jobs/{created.json()['job_id']}/result",
            headers=admin_headers,
        ).json()
        assert result["status"] == "failed_permanent"
        assert result["result"]["error_code"] == "validation_error"
        assert result["result"]["error_detail"] == "fairness_score_data_invalid; error_class=ValueError"


def test_publish_blocked_when_generation_diagnostics_fail(client, admin_headers, reviewer_headers):
    task_family_id = _create_published_task_family(client, admin_headers, reviewer_headers)

    task_family = case_repository.get_task_family(UUID(task_family_id))
    assert task_family is not None
    updated = task_family.model_copy(
        update={
            "status": "approved",
            "generation_diagnostics": {
                "diversity_passed": False,
                "diversity_fail_reason": "variant_diversity_threshold_not_met",
                "rubric_leakage_detected": False,
                "leakage_rule_hits": [],
                "grounding_coverage_score": 0.4,
            },
        }
    )
    case_repository.save_task_family(updated)

    blocked = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(approver_note="publish"),
    )
    assert blocked.status_code == 400
    assert "generation diagnostics" in blocked.json()["detail"].lower()


def test_publish_blocked_when_generation_grounding_is_missing(client, admin_headers, reviewer_headers):
    task_family_id = _create_published_task_family(client, admin_headers, reviewer_headers)

    task_family = case_repository.get_task_family(UUID(task_family_id))
    assert task_family is not None
    updated = task_family.model_copy(
        update={
            "status": "approved",
            "generation_diagnostics": {
                "diversity_passed": True,
                "diversity_fail_reason": None,
                "rubric_leakage_detected": False,
                "leakage_rule_hits": [],
            },
        }
    )
    case_repository.save_task_family(updated)

    blocked = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(approver_note="publish"),
    )
    assert blocked.status_code == 400
    assert "grounding coverage" in blocked.json()["detail"].lower()


def test_publish_blocked_when_generation_grounding_is_too_low(client, admin_headers, reviewer_headers):
    task_family_id = _create_published_task_family(client, admin_headers, reviewer_headers)

    task_family = case_repository.get_task_family(UUID(task_family_id))
    assert task_family is not None
    updated = task_family.model_copy(
        update={
            "status": "approved",
            "generation_diagnostics": {
                "diversity_passed": True,
                "diversity_fail_reason": None,
                "rubric_leakage_detected": False,
                "leakage_rule_hits": [],
                "grounding_coverage_score": 0.79,
            },
        }
    )
    case_repository.save_task_family(updated)

    blocked = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(approver_note="publish"),
    )
    assert blocked.status_code == 400
    assert "grounding coverage" in blocked.json()["detail"].lower()


def test_interpretation_view_serves_no_model_confidence(client, admin_headers, reviewer_headers, candidate_headers):
    from confidence_scan import confidence_leaks, stored_confidences

    session_id = _create_scored_session(client, admin_headers, reviewer_headers, candidate_headers)
    interpret = client.post(f"/v1/reports/{session_id}/interpret", json={"focus_dimensions": ["Diligence"]},
                            headers={**reviewer_headers, "Idempotency-Key": "interpretation-confidence"})
    view_id = _job_result(client, interpret.json()["job_id"], reviewer_headers)["view_id"]
    view = client.get(f"/v1/reports/{session_id}/interpretations/{view_id}", headers=reviewer_headers)
    assert stored_confidences(session_id) == [0.0]
    assert view.status_code == 200 and view.json()["breakdown"]["dimension_scores"]["diligence"] is not None
    assert confidence_leaks(view.json()) == []
