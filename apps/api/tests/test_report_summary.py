from helpers import (
    FIXTURE_GENERATE,
    append_test_scoring_events,
    create_frozen_session,
    create_validated_case,
    persist_scored_result,
    steps_score,
    valid_publish_payload,
)
import pytest
from sqlalchemy import event
from uuid import UUID, uuid4

from app.db.session import SessionLocal, engine
from app.models.model_calls import LLMCallRecordModel
from app.models.sessions import SessionModel
from app.schemas.contracts import EvaluatorConformance, Interpretation, Report, ScoreResult
from app.services.jobs import process_jobs_until_empty
from app.repositories.runtime import scoring_repository, session_repository
from app.services.score_run import (
    RubricProvenance,
    complete_score_run,
    record_score_run,
)
from app.services.scoring import EvaluatorSchemaInvalid
from app.repositories.store import store
from bound_family import publish_bound


def _seed_current_run_for_raw_artifact(session_id, score):
    """Create a completed+current run and return the score linked to it.

    The report-sanitization tests deliberately write a raw, unsanitized artifact
    straight to the store (bypassing save guards). WS10 A3 still requires the
    result to belong to a completed current run for the serving read to resolve
    it, so mint one here without going through the sanitizing save path.
    """
    run = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version=score.scorer_version,
        rubric=RubricProvenance(
            rubric_record_id="raw",
            version=score.rubric_version,
            owner_tenant_id=None,
        ),
        status="running",
        is_current=False,
    )
    complete_score_run(
        tenant_id="tenant_a", session_id=str(session_id), run_id=run["id"], status="completed"
    )
    return score.model_copy(update={"score_run_id": UUID(run["id"])})


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _assert_keys_absent(payload: object, forbidden: set[str]) -> None:
    if isinstance(payload, dict):
        assert forbidden.isdisjoint(payload), f"found forbidden keys: {forbidden.intersection(payload)}"
        for value in payload.values():
            _assert_keys_absent(value, forbidden)
    elif isinstance(payload, list):
        for value in payload:
            _assert_keys_absent(value, forbidden)


def _create_scored_session(client, admin_headers, reviewer_headers, candidate_headers):
    case_response = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Summary Endpoint Case",
            "scenario": "Investigate retention drop and propose root-cause hypotheses.",
            "artifacts": [{"type": "csv", "name": "retention.csv"}],
            "metrics": [],
            "allowed_tools": ["sql_workspace", "copilot"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace", "copilot"],
        },
    )
    assert case_response.status_code == 201
    case_id = case_response.json()["id"]

    generate_response = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "report-summary-generate-1"},
        json=FIXTURE_GENERATE,
    )
    assert generate_response.status_code == 202
    generate_payload = _job_result(client, generate_response.json()["job_id"], admin_headers)
    task_family_id = generate_payload["task_family"]["id"]

    review_response = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "ready"},
    )
    assert review_response.status_code == 200
    publish_response = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(approver_note="publish"),
    )
    assert publish_response.status_code == 200

    session_response = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={
            "task_family_id": task_family_id,
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": False, "retention_ttl_days": 30},
        },
    )
    assert session_response.status_code == 201
    session_id = session_response.json()["id"]

    append_test_scoring_events(
        session_id,
        [
            {"event_type": "sql_query_run", "payload": {}},
            {"event_type": "verification_step_completed", "payload": {}},
        ],
        producer="execution_runtime",
    )

    submit_response = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "I would isolate cohort anomalies before escalation."},
    )
    assert submit_response.status_code == 200

    score = steps_score(UUID(session_id)).model_copy(update={"trigger_codes": ["verified_ai_use"]})
    persist_scored_result(session_id, score, report=Report(
        session_id=score.session_id, score_result=score,
        interpretation=Interpretation(summary="Stored report.", suggestions=[])))
    with SessionLocal() as db:
        db.get(SessionModel, session_id).status = "scored"
        db.commit()
    return session_id


def test_scoring_repository_rejects_internal_evaluator_report_artifacts(client):
    session = create_frozen_session(
        candidate_id="candidate_bad_report_artifact",
        status="submitted",
    )
    score = steps_score(session.id)
    report = Report(
        session_id=score.session_id,
        score_result=score,
        interpretation=Interpretation(summary="Reviewer-facing summary: holistic_parse_failure.", suggestions=[]),
    )

    with pytest.raises(EvaluatorSchemaInvalid):
        scoring_repository.save_report(report)

    assert scoring_repository.get_report(score.session_id) is None


def test_report_summary_for_scored_session(client, admin_headers, reviewer_headers, candidate_headers):
    session_id = _create_scored_session(client, admin_headers, reviewer_headers, candidate_headers)

    response = client.get(f"/v1/reports/{session_id}/summary", headers=reviewer_headers)
    assert response.status_code == 200
    payload = response.json()
    assert payload["session_id"] == session_id
    assert payload["session_status"] == "scored"
    assert payload["report_available"] is True
    assert isinstance(payload["needs_human_review"], bool)
    assert isinstance(payload["trigger_codes"], list)
    assert payload["trigger_count"] == len(payload["trigger_codes"])
    assert isinstance(payload["last_scored_at"], str)
    assert payload["scoring_version_lock"]["scorer_version"] == "3e601a4d0"
    assert payload["has_human_review"] is False
    assert payload["final_score_source"] == "model"
    _assert_keys_absent(payload, {"confidence", "final_confidence", "decision_support"})
    assert isinstance(payload["score_diagnostics"], list)
    assert all("message" in item for item in payload["score_diagnostics"])
    full_report = client.get(f"/v1/reports/{session_id}", headers=reviewer_headers)
    assert full_report.status_code == 200
    full_report_payload = full_report.json()
    _assert_keys_absent(full_report_payload, {"confidence", "decision_support"})
    full_score = full_report_payload["score_result"]
    assert payload["overall_score"] == full_score["overall_score"]
    assert {
        dimension["key"]: dimension["score"]
        for dimension in payload["dimensions"]
    } == full_score["dimension_scores"]


def test_report_summary_surfaces_score_evidence_diagnostics(client, admin_headers, reviewer_headers, candidate_headers):
    session_id = _create_scored_session(client, admin_headers, reviewer_headers, candidate_headers)
    current_score = scoring_repository.get_score(session_id)
    assert current_score is not None
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "score_evidence_gap",
                "payload": {
                    "severity": "warning",
                    "dimension_key": "data_hygiene",
                    "message": "No matching data check event was observed.",
                    "expected_evidence_event_types": ["sql_query_run"],
                    "score_result_id": str(current_score.id),
                    "source": "monitor_v0",
                },
            }
        ], producer="scorer",
    )

    response = client.get(f"/v1/reports/{session_id}/summary", headers=reviewer_headers)
    assert response.status_code == 200
    diagnostics = response.json()["score_diagnostics"]
    assert {
        "event_type": "score_evidence_gap",
        "severity": "warning",
        "dimension_key": "data_hygiene",
        "message": "No matching data check event was observed.",
        "expected_evidence_event_types": ["sql_query_run"],
        "source": "monitor_v0",
    } in diagnostics


def test_report_summary_filters_score_diagnostics_to_latest_score_lineage(
    client, admin_headers, reviewer_headers, candidate_headers
):
    session_id = _create_scored_session(client, admin_headers, reviewer_headers, candidate_headers)
    current_score = scoring_repository.get_score(session_id)
    assert current_score is not None
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "score_evidence_gap",
                "payload": {
                    "severity": "warning",
                    "dimension_key": "old_score_attempt",
                    "message": "Stale retry diagnostic.",
                    "expected_evidence_event_types": ["old_event"],
                    "score_result_id": "old-score-result",
                    "source": "monitor_v0",
                },
            },
            {
                "event_type": "score_evidence_gap",
                "payload": {
                    "severity": "warning",
                    "dimension_key": "current_score_attempt",
                    "message": "Latest score diagnostic.",
                    "expected_evidence_event_types": ["current_event"],
                    "score_result_id": str(current_score.id),
                    "source": "monitor_v0",
                },
            },
            {
                "event_type": "score_evidence_gap",
                "payload": {
                    "severity": "warning",
                    "dimension_key": "legacy_unversioned",
                    "message": "Legacy diagnostic without score lineage.",
                    "expected_evidence_event_types": ["legacy_event"],
                    "source": "monitor_v0",
                },
            },
        ], producer="scorer",
    )

    response = client.get(f"/v1/reports/{session_id}/summary", headers=reviewer_headers)
    assert response.status_code == 200
    dimension_keys = {item["dimension_key"] for item in response.json()["score_diagnostics"]}

    assert "current_score_attempt" in dimension_keys
    assert "legacy_unversioned" in dimension_keys
    assert "old_score_attempt" not in dimension_keys


def test_report_summary_reports_llm_usage_by_agent_type(client, reviewer_headers):
    session = create_frozen_session(
        candidate_id="candidate_llm_usage",
        status="scored",
    )
    score = steps_score(session.id)
    # WS10 A3: the report is served only when tied to a completed current result,
    # so mint the run + result before writing the report.
    linked = _seed_current_run_for_raw_artifact(session.id, score)
    scoring_repository.save_score(linked)
    report = Report(
        session_id=linked.session_id,
        score_result=linked,
        interpretation=Interpretation(summary="Reviewer-facing summary.", suggestions=[]),
    )
    scoring_repository.save_report(report)

    with SessionLocal() as db:
        db.add_all(
            [
                LLMCallRecordModel(
                    id=str(uuid4()),
                    tenant_id="tenant_a",
                    agent_type="evaluator",
                    provider="litellm",
                    model_id_called="anthropic/claude-opus-4-6",
                    model_id_served="bedrock/global.anthropic.claude-opus-4-6-v1",
                    purpose="score_dimension",
                    session_id=str(session.id),
                    job_id="score-job-1",
                    request_fingerprint="5" * 64,
                    request_params={},
                    raw_response_body='{"key":"data_hygiene","score":4}',
                    latency_ms=100,
                    prompt_tokens=30,
                    completion_tokens=10,
                    total_tokens=40,
                ),
                LLMCallRecordModel(
                    id=str(uuid4()),
                    tenant_id="tenant_a",
                    agent_type="evaluator",
                    provider="litellm",
                    model_id_called="anthropic/claude-opus-4-6",
                    model_id_served="bedrock/global.anthropic.claude-opus-4-6-v1",
                    purpose="score_holistic",
                    session_id=str(session.id),
                    job_id="score-job-1",
                    request_fingerprint="6" * 64,
                    request_params={},
                    raw_response_body='{"overall_score":0.72}',
                    latency_ms=120,
                    prompt_tokens=20,
                    completion_tokens=15,
                    total_tokens=35,
                ),
                LLMCallRecordModel(
                    id=str(uuid4()),
                    tenant_id="tenant_a",
                    agent_type="assistant",
                    provider="litellm",
                    model_id_called="chatgpt/gpt-5.2",
                    model_id_served="openai.gpt-5.2",
                    purpose="assistant_hint",
                    session_id=str(session.id),
                    request_fingerprint="7" * 64,
                    request_params={},
                    raw_response_body='{"message":"bounded hint"}',
                    latency_ms=80,
                    prompt_tokens=12,
                    completion_tokens=8,
                    total_tokens=20,
                ),
                LLMCallRecordModel(
                    id=str(uuid4()),
                    tenant_id="tenant_a",
                    agent_type="assistant",
                    provider="litellm",
                    model_id_called="chatgpt/gpt-5.2",
                    model_id_served="openai.gpt-5.2",
                    purpose="assistant_hint",
                    session_id=str(session.id),
                    request_fingerprint="8" * 64,
                    request_params={},
                    raw_response_body='{"message":"null prompt token row"}',
                    latency_ms=90,
                    prompt_tokens=None,
                    completion_tokens=3,
                    total_tokens=None,
                ),
            ]
        )
        db.commit()

    llm_selects: list[str] = []

    def _capture_llm_select(conn, cursor, statement, parameters, context, executemany):
        normalized = statement.lower()
        if normalized.lstrip().startswith("select") and "llm_call_records" in normalized:
            llm_selects.append(statement)

    event.listen(engine, "before_cursor_execute", _capture_llm_select)
    try:
        response = client.get(f"/v1/reports/{session.id}/summary", headers=reviewer_headers)
    finally:
        event.remove(engine, "before_cursor_execute", _capture_llm_select)

    assert response.status_code == 200
    usage = response.json()["llm_usage"]
    assert llm_selects
    assert all("raw_response_body" not in statement.lower() for statement in llm_selects)
    assert any(
        "count(" in statement.lower()
        and "sum(" in statement.lower()
        and "group by" in statement.lower()
        for statement in llm_selects
    )
    assert usage["total_calls"] == 4
    assert usage["prompt_tokens"] == 62
    assert usage["completion_tokens"] == 36
    assert usage["total_tokens"] == 98
    assert usage["by_agent_type"] == [
        {
            "agent_type": "assistant",
            "total_calls": 2,
            "prompt_tokens": 12,
            "completion_tokens": 11,
            "total_tokens": 23,
        },
        {
            "agent_type": "evaluator",
            "total_calls": 2,
            "prompt_tokens": 50,
            "completion_tokens": 25,
            "total_tokens": 75,
        },
    ]
    assert "cost" not in usage
    assert "estimated_cost_usd" not in usage


def test_report_summary_filters_internal_evaluator_triggers(client, reviewer_headers):
    session = create_frozen_session(
        candidate_id="candidate_internal_trigger_filter",
        status="scored",
    )
    score = ScoreResult.model_validate(steps_score(session.id).model_dump() | dict(
        trigger_codes=[
            "verified_ai_use",
            "llm_parse_failure:data_hygiene",
            "holistic_parse_failure",
            "llm_budget_exceeded",
            "low_confidence",
        ],
        trigger_evidence={
            "verified_ai_use": [
                {
                    "source": "scoring_artifact",
                    "detail": "Candidate verified AI output before reuse.",
                }
            ],
            "llm_parse_failure:data_hygiene": [
                {
                    "source": "scoring_artifact",
                    "detail": "Internal parser diagnostic must not reach public reports.",
                }
            ],
            "low_confidence": [
                {
                    "source": "score_summary",
                    "detail": "Score confidence is below the human-review threshold.",
                    "metric_name": "confidence",
                    "metric_value": 0.71,
                }
            ],
        },
    ))
    report = Report(
        session_id=session.id,
        score_result=score,
        interpretation=Interpretation(summary="Reviewer-facing summary.", suggestions=[]),
    )
    # Simulate a legacy/raw artifact so public surfaces keep filtering old diagnostics.
    raw_score = _seed_current_run_for_raw_artifact(session.id, score)
    store.scores[str(raw_score.id)] = raw_score.model_dump(mode="json")
    store.reports[session.id] = report.model_dump(mode="json")

    summary_response = client.get(f"/v1/reports/{session.id}/summary", headers=reviewer_headers)
    assert summary_response.status_code == 200
    summary = summary_response.json()
    assert summary["trigger_codes"] == ["verified_ai_use"]
    assert summary["trigger_count"] == 1
    _assert_keys_absent(summary, {"confidence", "final_confidence", "decision_support"})

    report_response = client.get(f"/v1/reports/{session.id}", headers=reviewer_headers)
    assert report_response.status_code == 200
    report_payload = report_response.json()
    assert report_payload["score_result"]["trigger_codes"] == ["verified_ai_use"]
    assert set(report_payload["score_result"]["trigger_evidence"]) == {"verified_ai_use"}
    _assert_keys_absent(report_payload, {"confidence", "decision_support"})

    employer_response = client.get(f"/v1/employer/reports/{session.id}", headers=reviewer_headers)
    assert employer_response.status_code == 200
    employer_payload = employer_response.json()
    assert employer_payload["report"]["score_result"]["trigger_codes"] == ["verified_ai_use"]
    assert set(employer_payload["report"]["score_result"]["trigger_evidence"]) == {"verified_ai_use"}
    employer_summary = employer_response.json()["summary"]
    assert employer_summary["trigger_codes"] == ["verified_ai_use"]
    _assert_keys_absent(employer_payload, {"confidence", "final_confidence", "decision_support"})


def test_report_public_reads_sanitize_invalid_evaluator_conformance_metadata(client, reviewer_headers):
    session = create_frozen_session(
        candidate_id="candidate_invalid_conformance_filter",
        status="scored",
    )
    score = ScoreResult.model_validate(steps_score(session.id).model_dump() | dict(
        trigger_codes=["low_confidence"],
        trigger_evidence={
            "low_confidence": [
                {
                    "source": "score_summary",
                    "detail": "Score confidence is below the human-review threshold.",
                }
            ],
        },
        evaluator_conformance=EvaluatorConformance(
            evaluator_used=True,
            status="valid",
            schema_valid=False,
            dimension_outputs_expected=2,
            dimension_outputs_valid=1,
            dimension_unrepaired_failures=1,
            budget_exceeded=True,
        ),
    ))
    report = Report(
        session_id=session.id,
        score_result=score,
        interpretation=Interpretation(summary="Reviewer-facing summary.", suggestions=[]),
    )
    # Simulate a stale/direct artifact that bypassed repository save guards.
    raw_score = _seed_current_run_for_raw_artifact(session.id, score)
    store.scores[str(raw_score.id)] = raw_score.model_dump(mode="json")
    store.reports[session.id] = report.model_dump(mode="json")

    report_response = client.get(f"/v1/reports/{session.id}", headers=reviewer_headers)
    assert report_response.status_code == 200
    conformance = report_response.json()["score_result"]["evaluator_conformance"]
    assert conformance["status"] == "not_applicable"
    assert conformance["evaluator_used"] is False
    assert conformance["schema_valid"] is None
    assert conformance["dimension_unrepaired_failures"] == 0
    assert conformance["budget_exceeded"] is False

    employer_response = client.get(f"/v1/employer/reports/{session.id}", headers=reviewer_headers)
    assert employer_response.status_code == 200
    employer_conformance = employer_response.json()["report"]["score_result"]["evaluator_conformance"]
    assert employer_conformance == conformance

def test_report_summary_for_active_session_without_report(client, admin_headers, reviewer_headers):
    case_response = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Summary Empty Report Case",
            "scenario": "Inspect active user dip.",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["sql_workspace"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace"],
        },
    )
    assert case_response.status_code == 201
    case_id = case_response.json()["id"]

    generate_response = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "report-summary-generate-2"},
        json=FIXTURE_GENERATE,
    )
    assert generate_response.status_code == 202
    generate_payload = _job_result(client, generate_response.json()["job_id"], admin_headers)
    task_family_id = generate_payload["task_family"]["id"]

    client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve"},
    )
    publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(approver_note="publish"),
    )

    session_response = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={
            "task_family_id": task_family_id,
            "candidate_id": "candidate_2",
            "policy": {"raw_content_opt_in": False, "retention_ttl_days": 30},
        },
    )
    assert session_response.status_code == 201
    session_id = session_response.json()["id"]

    response = client.get(f"/v1/reports/{session_id}/summary", headers=reviewer_headers)
    assert response.status_code == 200
    payload = response.json()
    assert payload["session_id"] == session_id
    assert payload["session_status"] == "active"
    assert payload["report_available"] is False
    assert payload["needs_human_review"] is None
    assert payload["trigger_codes"] == []
    assert payload["trigger_count"] == 0
    assert payload["last_scored_at"] is None
    assert payload["has_human_review"] is False
    assert payload["final_score_source"] is None
    _assert_keys_absent(payload, {"confidence", "final_confidence", "decision_support"})
    assert payload["score_diagnostics"] == []


def test_report_excludes_score_derived_disposition_and_confidence(
    client, admin_headers, reviewer_headers, candidate_headers
):
    session_id = _create_scored_session(client, admin_headers, reviewer_headers, candidate_headers)

    response = client.get(f"/v1/reports/{session_id}", headers=reviewer_headers)
    assert response.status_code == 200
    payload = response.json()
    _assert_keys_absent(payload, {"confidence", "decision_support"})
    serialized = str(payload)
    assert "do_not_advance" not in serialized
    assert "'advance'" not in serialized


def test_report_human_review_crud_and_summary_override(
    client, admin_headers, reviewer_headers, candidate_headers
):
    session_id = _create_scored_session(client, admin_headers, reviewer_headers, candidate_headers)

    initial = client.get(
        f"/v1/reports/{session_id}/human-review",
        headers=reviewer_headers,
    )
    assert initial.status_code == 200
    assert initial.json()["session_id"] == session_id
    assert initial.json()["notes_markdown"] is None
    assert initial.json()["override_overall_score"] is None
    report = scoring_repository.get_report(UUID(session_id))
    assert report is not None
    override_keys = list(report.score_result.dimension_scores)[:2]

    updated = client.put(
        f"/v1/reports/{session_id}/human-review",
        headers=reviewer_headers,
        json={
            "review_status": "overridden",
            "notes_markdown": "Candidate solved SQL checks well but escalated late.",
            "tags": ["late_escalation", "strong_sql"],
            "override_overall_score": 0.74,
            "dimension_overrides": {override_keys[0]: 0.86, override_keys[1]: 0.62},
        },
    )
    assert updated.status_code == 200
    payload = updated.json()
    assert payload["session_id"] == session_id
    assert payload["notes_markdown"].startswith("Candidate solved SQL checks")
    assert payload["tags"] == ["late_escalation", "strong_sql"]
    assert payload["review_status"] == "overridden"
    assert payload["override_overall_score"] == 0.74
    assert "override_confidence" not in payload
    assert payload["dimension_overrides"][override_keys[1]] == 0.62
    assert payload["reviewer_id"] == "hiring_specialist_1"

    observed_memory = next(
        item
        for item in store.memory_entries.values()
        if item["source_entity_type"] == "human_review" and item["source_entity_id"] == session_id
    )
    assert observed_memory["status"] == "reviewed"
    assert observed_memory["metadata_json"]["calibration_zone"] == "observed"
    assert observed_memory["metadata_json"]["approved_calibration_asset"] is False

    summary = client.get(f"/v1/reports/{session_id}/summary", headers=reviewer_headers)
    assert summary.status_code == 200
    summary_payload = summary.json()
    assert summary_payload["has_human_review"] is True
    assert summary_payload["human_review_status"] == "overridden"
    assert summary_payload["final_score_source"] == "human_override"
    assert "final_confidence" not in summary_payload

    audit_logs = client.get(
        "/v1/audit-logs?action=update&resource_type=human_review",
        headers=admin_headers,
    )
    assert audit_logs.status_code == 200
    audit_entry = next(
        item
        for item in audit_logs.json()["items"]
        if item["resource_id"] == session_id
    )
    metadata = audit_entry["metadata"]
    assert metadata["review_status"] == "overridden"
    assert metadata["rationale_present"] is True
    assert metadata["rationale_length"] == len("Candidate solved SQL checks well but escalated late.")
    assert metadata["dimension_override_count"] == 2
    assert metadata["human_review_source"] == "report_human_review"
    assert "Candidate solved SQL checks" not in str(metadata)


def test_report_human_review_override_requires_rationale(
    client, admin_headers, reviewer_headers, candidate_headers
):
    session_id = _create_scored_session(client, admin_headers, reviewer_headers, candidate_headers)

    missing_rationale = client.put(
        f"/v1/reports/{session_id}/human-review",
        headers=reviewer_headers,
        json={
            "review_status": "overridden",
            "override_overall_score": 0.74,
        },
    )
    assert missing_rationale.status_code == 422
    assert missing_rationale.json()["detail"] == "Human review rationale is required for approved, challenged, or overridden reviews"

    contradictory_status = client.put(
        f"/v1/reports/{session_id}/human-review",
        headers=reviewer_headers,
        json={
            "review_status": "approved",
            "notes_markdown": "Reviewer approved the evidence, but also attempted to override the score.",
            "override_overall_score": 0.74,
        },
    )
    assert contradictory_status.status_code == 422
    assert contradictory_status.json()["detail"] == "Reviewer overrides require review_status=overridden"


def test_report_human_review_rejects_unknown_dimension_override(
    client, admin_headers, reviewer_headers, candidate_headers
):
    session_id = _create_scored_session(client, admin_headers, reviewer_headers, candidate_headers)

    response = client.put(
        f"/v1/reports/{session_id}/human-review",
        headers=reviewer_headers,
        json={
            "review_status": "overridden",
            "notes_markdown": "Attempted an override outside the scored rubric.",
            "dimension_overrides": {"invented_dimension": 0.8},
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Unknown rubric dimension overrides: invented_dimension"
    assert UUID(session_id) not in store.human_reviews


def test_report_human_review_candidate_forbidden(
    client, admin_headers, reviewer_headers, candidate_headers
):
    session_id = _create_scored_session(client, admin_headers, reviewer_headers, candidate_headers)
    forbidden = client.put(
        f"/v1/reports/{session_id}/human-review",
        headers=candidate_headers,
        json={"notes_markdown": "attempt"},
    )
    assert forbidden.status_code == 403
