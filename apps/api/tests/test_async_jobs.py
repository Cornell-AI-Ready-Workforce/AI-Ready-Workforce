from helpers import (
    append_test_scoring_events,
    bootstrap_published_session,
    create_validated_case,
    enqueue_live_score_job_for_test,
    persist_scored_result,
    steps_score,
    valid_publish_payload,
)
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete

from app.core.config import get_settings
from app.core.principal_context import with_principal
from app.db.session import SessionLocal
from app.models.jobs import (
    JobDispatchSummaryModel,
    JobRunModel,
)
from app.models.model_calls import (
    LLMCallRecordModel,
)
from app.services import jobs
from app.services.job_dispatch import list_tenants_with_pending_jobs, worker_principal_for_tenant
from app.services.jobs import (
    ERROR_CODE_EVALUATOR_SCHEMA_INVALID,
    ERROR_CODE_INTERNAL,
    ERROR_CODE_VALIDATION,
    _failed_step_for,
    _is_permanent_job_error,
    process_jobs_once,
)
from bound_family import publish_bound
from retired_rows import store_job


def _drain_jobs(limit=20):
    processed = 0
    for _ in range(limit):
        if not process_jobs_once():
            break
        processed += 1
    return processed


def _submit_failing_generate_job(
    client,
    admin_headers,
    monkeypatch,
    *,
    error_detail: str,
    idempotency_key: str,
) -> str:
    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": f"Failing generation {idempotency_key}",
            "scenario": "Exercise durable generation failure handling.",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": [],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["copilot"],
        },
    )
    assert case.status_code == 201

    def _fail_generation(_case, **_kwargs):
        raise ValueError(error_detail)

    monkeypatch.setattr("app.services.generate_job.generate_from_case", _fail_generation)
    submitted = client.post(
        f"/v1/cases/{case.json()['id']}/generate",
        headers={**admin_headers, "Idempotency-Key": idempotency_key},
    )
    assert submitted.status_code == 202
    return submitted.json()["job_id"]


def _make_job_due(job_id: str) -> None:
    with SessionLocal() as db:
        row = db.get(JobRunModel, job_id)
        assert row is not None
        row.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()


def test_budget_exceeded_evaluator_schema_error_retries() -> None:
    assert _is_permanent_job_error(
        "score",
        ERROR_CODE_EVALUATOR_SCHEMA_INVALID,
        "evaluator_schema_invalid:llm_parse_failure:task_framing,budget_exceeded",
    ) is False
    assert _is_permanent_job_error(
        "score",
        ERROR_CODE_EVALUATOR_SCHEMA_INVALID,
        "evaluator_schema_invalid:schema_valid_false",
    ) is True
    assert _is_permanent_job_error("score", ERROR_CODE_VALIDATION, "not_submitted") is True


def test_generation_output_validation_retry_boundary() -> None:
    retryable_details = (
        "material_synthesis_ungrounded:known_failure_cases",
        "material_synthesis_incomplete:hidden_ground_truth",
        "material_synthesis_missing:materials",
        "material_synthesis_unexpected:invented_material",
        "material_synthesis_duplicate:stakeholder_brief",
        "material_synthesis_invalid_json:material_0_not_an_object",
        "candidate_prompt_leakage_detected:hidden_ground_truth",
        (
            "candidate_prompt_leakage_detected:reviewer_grounding_overlap:"
            'hidden_ground_truth:"queue seventeen is fraudulent"'
        ),
        "candidate_prompt_scaffolding_detected:rubric",
    )
    for detail in retryable_details:
        assert _is_permanent_job_error("generate", ERROR_CODE_VALIDATION, detail) is False
        assert _failed_step_for("generate", ERROR_CODE_VALIDATION, detail) == "generate_content"

    persist_retryable_details = (
        "material_synthesis_persist_missing:materials",
        "material_synthesis_persist_missing:known_failure_cases",
        "material_synthesis_persist_incomplete:known_failure_cases",
    )
    for detail in persist_retryable_details:
        assert _is_permanent_job_error("generate", ERROR_CODE_VALIDATION, detail) is False
        assert _failed_step_for("generate", ERROR_CODE_VALIDATION, detail) == "persist_outputs"

    permanent_details = (
        "material_synthesis_context_missing:role_context",
        "material_synthesis_context_invalid:materials_hints",
        "material_synthesis_persist_missing:ai_use_policy",
        "material_synthesis_persist_missing:ai_use_policy:extra",
        "material_synthesis_source_pack_changed",
        "material_synthesis_source_pack_approved",
        "material_synthesis_placeholder_output",
        "case_blueprint_validation_failed",
    )
    for detail in permanent_details:
        assert _is_permanent_job_error("generate", ERROR_CODE_VALIDATION, detail) is True

    for detail in (
        "candidate_prompt_leakage_detected:hidden_ground_truth",
        "candidate_prompt_scaffolding_detected:rubric",
    ):
        assert _is_permanent_job_error("score", ERROR_CODE_VALIDATION, detail) is True
        assert _failed_step_for("score", ERROR_CODE_VALIDATION, detail) == "load_session"

    assert (
        _is_permanent_job_error(
            "generate",
            ERROR_CODE_INTERNAL,
            "variant_generation_invalid_json:variants_missing",
        )
        is False
    )


def test_generate_persist_errors_map_to_persist_outputs() -> None:
    persist_details = (
        "material_synthesis_persist_missing:materials",
        "material_synthesis_placeholder_output",
        "material_synthesis_source_pack_missing",
        "material_synthesis_source_pack_origin_changed",
        "material_synthesis_source_pack_deprecated",
        "material_synthesis_source_pack_approved",
        "material_synthesis_source_pack_changed",
        "material_synthesis_persist_missing:ai_use_policy",
        "material_synthesis_persist_missing:known_failure_cases",
        "material_synthesis_persist_incomplete:known_failure_cases",
    )

    for detail in persist_details:
        assert _failed_step_for("generate", ERROR_CODE_VALIDATION, detail) == "persist_outputs"


def test_generate_is_async_submit_and_result(client, admin_headers):
    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Async Generation",
            "scenario": "Investigate anomaly.",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["sql_workspace"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace"],
        },
    )
    assert case.status_code == 201
    case_id = case.json()["id"]

    submit = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "gen-key-1"},
    )
    assert submit.status_code == 202
    job_id = submit.json()["job_id"]

    status_pending = client.get(f"/v1/jobs/{job_id}", headers=admin_headers)
    assert status_pending.status_code == 200
    assert status_pending.json()["status"] in {"pending", "running"}
    assert status_pending.json()["attempt_count"] == 0
    assert status_pending.json()["max_attempts"] >= 1

    assert _drain_jobs() >= 1

    status_done = client.get(f"/v1/jobs/{job_id}", headers=admin_headers)
    assert status_done.status_code == 200
    assert status_done.json()["status"] == "completed"

    result = client.get(f"/v1/jobs/{job_id}/result", headers=admin_headers)
    assert result.status_code == 200
    payload = result.json()["result"]
    assert payload["task_family"]["id"]
    assert len(payload["task_family"]["variants"]) >= 3


def test_generate_fixture_respects_variant_count(client, admin_headers):
    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Fixture Variant Count",
            "scenario": "Deterministic fixture generation",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["sql_workspace", "python_workspace"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace", "python_workspace"],
        },
    )
    assert case.status_code == 201
    case_id = case.json()["id"]

    submit = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "fixture-variant-count-12"},
        json={"mode": "fixture", "template_id": "tpl_assessment_quality", "variant_count": 12},
    )
    assert submit.status_code == 202
    job_id = submit.json()["job_id"]

    _drain_jobs()
    result = client.get(f"/v1/jobs/{job_id}/result", headers=admin_headers)
    assert result.status_code == 200
    payload = result.json()["result"]
    assert len(payload["task_family"]["variants"]) == 12


def test_generate_live_respects_variant_count_and_variant_metadata(client, admin_headers):
    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Live Variant Count",
            "scenario": "Live generation with deterministic provider mock",
            "artifacts": [{"type": "csv", "name": "orders.csv"}],
            "metrics": [],
            "allowed_tools": ["sql_workspace", "python_workspace", "dashboard_workspace"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace", "python_workspace", "dashboard_workspace"],
        },
    )
    assert case.status_code == 201
    case_id = case.json()["id"]

    submit = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "live-variant-count-12"},
        json={"mode": "live", "variant_count": 12},
    )
    assert submit.status_code == 202
    job_id = submit.json()["job_id"]

    _drain_jobs()
    result = client.get(f"/v1/jobs/{job_id}/result", headers=admin_headers)
    assert result.status_code == 200
    payload = result.json()["result"]
    variants = payload["task_family"]["variants"]
    assert len(variants) == 12
    assert variants[0]["skill"]
    assert variants[0]["difficulty_level"]
    assert variants[0]["round_hint"]
    assert variants[0]["estimated_minutes"] is not None
    assert isinstance(variants[0]["deliverables"], list)
    assert isinstance(variants[0]["artifact_refs"], list)


def test_score_job_result_surfaces_llm_usage_to_staff_only(
    client,
    admin_headers,
    reviewer_headers,
    candidate_headers,
):
    session_id = bootstrap_published_session(client, admin_headers, idem="score-job-usage-gen")["session_id"]
    append_test_scoring_events(
        session_id,
        [{"event_type": "sql_query_run", "payload": {}}],
        producer="execution_runtime",
    )
    client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "summary"},
    )
    # A completed score job that wrote a steps_v1 run (L541).
    run_id = persist_scored_result(session_id, steps_score(session_id)).score_run_id
    score_job_id = store_job("score", session_id, request={}, result={"session_id": session_id}, run_id=run_id)

    with SessionLocal() as db:
        db.execute(delete(LLMCallRecordModel).where(LLMCallRecordModel.session_id == session_id))
        db.add_all(
            [
                LLMCallRecordModel(
                    id="score-job-usage-eval-1",
                    tenant_id="tenant_a",
                    agent_type="evaluator",
                    provider="litellm",
                    model_id_called="anthropic/claude-opus-4-6",
                    model_id_served="bedrock/global.anthropic.claude-opus-4-6-v1",
                    purpose="score_dimension",
                    session_id=session_id,
                    job_id=score_job_id,
                    request_fingerprint="3" * 64,
                    request_params={},
                    raw_response_body='{"raw":"do not expose"}',
                    latency_ms=100,
                    prompt_tokens=30,
                    completion_tokens=10,
                    total_tokens=40,
                ),
                LLMCallRecordModel(
                    id="score-job-usage-assistant-1",
                    tenant_id="tenant_a",
                    agent_type="assistant",
                    provider="litellm",
                    model_id_called="chatgpt/gpt-5.2",
                    model_id_served="openai.gpt-5.2",
                    purpose="assistant_hint",
                    session_id=session_id,
                    request_fingerprint="4" * 64,
                    request_params={},
                    raw_response_body='{"raw":"also do not expose"}',
                    latency_ms=80,
                    prompt_tokens=12,
                    completion_tokens=8,
                    total_tokens=20,
                ),
            ]
        )
        db.commit()

    staff_result = client.get(f"/v1/jobs/{score_job_id}/result", headers=reviewer_headers)
    assert staff_result.status_code == 200
    staff_payload = staff_result.json()["result"]
    assert staff_payload["llm_usage"] == {
        "total_calls": 2,
        "prompt_tokens": 42,
        "completion_tokens": 18,
        "total_tokens": 60,
        "by_agent_type": [
            {
                "agent_type": "assistant",
                "total_calls": 1,
                "prompt_tokens": 12,
                "completion_tokens": 8,
                "total_tokens": 20,
            },
            {
                "agent_type": "evaluator",
                "total_calls": 1,
                "prompt_tokens": 30,
                "completion_tokens": 10,
                "total_tokens": 40,
            },
        ],
    }
    assert "do not expose" not in staff_result.text
    assert "raw_response_body" not in staff_result.text

    candidate_status = client.get(
        f"/v1/jobs/{score_job_id}",
        headers=candidate_headers,
    )
    assert candidate_status.status_code == 200
    assert set(candidate_status.json()) == {
        "job_id",
        "status",
        "stage",
        "progress",
        "current_step",
        "error_code",
    }

    candidate_session_status = client.get(
        f"/v1/sessions/{session_id}/scoring-job",
        headers=candidate_headers,
    )
    assert candidate_session_status.status_code == 200
    assert candidate_session_status.json() == candidate_status.json()

    candidate_result = client.get(f"/v1/jobs/{score_job_id}/result", headers=candidate_headers)
    assert candidate_result.status_code == 200
    assert candidate_result.json() == candidate_status.json()
    candidate_payload = candidate_result.text.lower()
    for forbidden in (
        "result",
        "overall_score",
        "confidence",
        "needs_human_review",
        "dimension_evidence",
        "evaluator_conformance",
        "llm_usage",
        "error_detail",
        "last_error",
        "lease_owner",
        "lease_expires_at",
        "attempt_count",
        "max_attempts",
        "target_id",
        "target_type",
    ):
        assert forbidden not in candidate_payload


def test_async_endpoints_require_idempotency_key(client, admin_headers):
    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Missing Idempotency",
            "scenario": "Scenario",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": [],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["copilot"],
        },
    )
    case_id = case.json()["id"]

    no_key = client.post(f"/v1/cases/{case_id}/generate", headers=admin_headers)
    assert no_key.status_code == 400

    missing_export_key = client.post(
        "/v1/exports",
        headers=admin_headers,
        json={"session_id": "00000000-0000-0000-0000-000000000100"},
    )
    assert missing_export_key.status_code == 400


def test_job_result_pending_returns_explicit_status(client, admin_headers):
    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Pending Result Status",
            "scenario": "Scenario",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": [],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["copilot"],
        },
    )
    case_id = case.json()["id"]

    submit = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "pending-result-1"},
    )
    job_id = submit.json()["job_id"]

    pending_result = client.get(f"/v1/jobs/{job_id}/result", headers=admin_headers)
    assert pending_result.status_code == 200
    payload = pending_result.json()
    assert payload["status"] in {"pending", "running", "retrying"}
    assert payload["result"]["error_code"] == "job_not_ready"
    assert payload["result"]["error_detail"] == "Job result not available yet"

    job_status = client.get(f"/v1/jobs/{job_id}", headers=admin_headers)
    assert job_status.status_code == 200
    assert isinstance(job_status.json().get("current_step"), str)


def test_job_retry_backoff_and_dead_letter(client, admin_headers, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "worker_max_attempts_default", 2)
    monkeypatch.setattr(settings, "worker_retry_base_seconds", 120.0)

    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Retry Backoff",
            "scenario": "Scenario",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": [],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["copilot"],
        },
    )
    case_id = case.json()["id"]

    def _boom(_case, **_kwargs):
        raise RuntimeError("forced_generation_failure")

    monkeypatch.setattr("app.services.generate_job.generate_from_case", _boom)
    submit = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "retry-case-1"},
    )
    job_id = submit.json()["job_id"]

    assert process_jobs_once() is True

    retry_status = client.get(f"/v1/jobs/{job_id}", headers=admin_headers)
    assert retry_status.status_code == 200
    retry_payload = retry_status.json()
    assert retry_payload["status"] == "retrying"
    assert retry_payload["next_attempt_at"] is not None
    assert retry_payload["attempt_count"] == 1
    assert retry_payload["max_attempts"] == 2
    assert retry_payload["last_error_code"] == "internal_error"
    assert retry_payload["last_error_detail"] == "error_class=RuntimeError"
    assert retry_payload["failed_step"] == "generate_content"

    # Backoff should prevent immediate re-run.
    assert process_jobs_once() is False

    with SessionLocal() as db:
        row = db.get(JobRunModel, job_id)
        assert row is not None
        row.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()

    assert process_jobs_once() is True

    failed_status = client.get(f"/v1/jobs/{job_id}", headers=admin_headers)
    assert failed_status.status_code == 200
    assert failed_status.json()["status"] == "failed_permanent"
    assert failed_status.json()["attempt_count"] == 2
    assert failed_status.json()["max_attempts"] == 2
    assert failed_status.json()["last_error_code"] == "internal_error"
    assert failed_status.json()["last_error_detail"] == "error_class=RuntimeError"
    assert failed_status.json()["failed_step"] == "generate_content"

    failed_result = client.get(f"/v1/jobs/{job_id}/result", headers=admin_headers)
    assert failed_result.status_code == 200
    failed_payload = failed_result.json()
    assert failed_payload["status"] == "failed_permanent"
    assert failed_payload["result"]["error_code"] == "internal_error"
    assert isinstance(failed_payload["result"].get("failed_step"), str)

    dead_letter = client.get("/v1/jobs?status=failed_permanent", headers=admin_headers)
    assert dead_letter.status_code == 200
    job_ids = {item["job_id"] for item in dead_letter.json()["items"]}
    assert job_id in job_ids


def test_sampled_output_guard_retries_after_first_attempt(
    client, admin_headers, monkeypatch
):
    settings = get_settings()
    monkeypatch.setattr(settings, "worker_max_attempts_default", 3)
    monkeypatch.setattr(settings, "worker_retry_base_seconds", 2.0)
    detail = "candidate_prompt_leakage_detected:hidden_ground_truth"
    job_id = _submit_failing_generate_job(
        client,
        admin_headers,
        monkeypatch,
        error_detail=detail,
        idempotency_key="synthesis-quality-retry-attempt-1",
    )

    assert process_jobs_once() is True

    status = client.get(f"/v1/jobs/{job_id}", headers=admin_headers)
    assert status.status_code == 200
    assert status.json()["status"] == "retrying"
    assert status.json()["attempt_count"] == 1
    assert status.json()["max_attempts"] == 3
    assert status.json()["last_error_code"] == "validation_error"
    assert status.json()["last_error_detail"] == "candidate_prompt_leakage_detected:; error_class=ValueError"
    assert status.json()["failed_step"] == "generate_content"
    with SessionLocal() as db:
        row = db.get(JobRunModel, job_id)
        assert row is not None
        assert row.next_attempt_at - row.updated_at == timedelta(seconds=2)


def test_sampled_output_guard_exhausts_attempt_budget_with_last_detail(
    client, admin_headers, monkeypatch
):
    settings = get_settings()
    monkeypatch.setattr(settings, "worker_max_attempts_default", 3)
    monkeypatch.setattr(settings, "worker_retry_base_seconds", 2.0)
    detail = "candidate_prompt_scaffolding_detected:rubric"
    job_id = _submit_failing_generate_job(
        client,
        admin_headers,
        monkeypatch,
        error_detail=detail,
        idempotency_key="synthesis-quality-exhaust-attempts",
    )

    assert process_jobs_once() is True
    _make_job_due(job_id)
    assert process_jobs_once() is True
    with SessionLocal() as db:
        row = db.get(JobRunModel, job_id)
        assert row is not None
        assert row.status == "retrying"
        assert row.next_attempt_at - row.updated_at == timedelta(seconds=4)
    _make_job_due(job_id)
    assert process_jobs_once() is True

    status = client.get(f"/v1/jobs/{job_id}", headers=admin_headers)
    assert status.status_code == 200
    assert status.json()["status"] == "failed_permanent"
    assert status.json()["attempt_count"] == 3
    assert status.json()["last_error_code"] == "validation_error"
    assert status.json()["last_error_detail"] == "candidate_prompt_scaffolding_detected:; error_class=ValueError"
    assert status.json()["failed_step"] == "generate_content"
    result = client.get(f"/v1/jobs/{job_id}/result", headers=admin_headers)
    assert result.status_code == 200
    assert result.json()["result"]["error_code"] == "validation_error"
    assert result.json()["result"]["error_detail"] == "candidate_prompt_scaffolding_detected:; error_class=ValueError"
    assert result.json()["result"]["failed_step"] == "generate_content"


def test_synthesis_context_missing_stays_permanent_on_first_attempt(
    client, admin_headers, monkeypatch
):
    settings = get_settings()
    monkeypatch.setattr(settings, "worker_max_attempts_default", 3)
    detail = "material_synthesis_context_missing:role_context"
    job_id = _submit_failing_generate_job(
        client,
        admin_headers,
        monkeypatch,
        error_detail=detail,
        idempotency_key="synthesis-context-missing-permanent",
    )

    assert process_jobs_once() is True

    status = client.get(f"/v1/jobs/{job_id}", headers=admin_headers)
    assert status.status_code == 200
    assert status.json()["status"] == "failed_permanent"
    assert status.json()["attempt_count"] == 1
    assert status.json()["max_attempts"] == 3
    assert status.json()["last_error_code"] == "validation_error"
    assert status.json()["last_error_detail"] == "material_synthesis_context_missing; error_class=ValueError"
    assert status.json()["failed_step"] == "load_case"


def test_timeout_error_code_is_standardized(client, admin_headers, monkeypatch):
    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Timeout Classification",
            "scenario": "Scenario",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": [],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["copilot"],
        },
    )
    case_id = case.json()["id"]

    def _timeout(_case, **_kwargs):
        raise TimeoutError("provider execution timed out")

    monkeypatch.setattr("app.services.generate_job.generate_from_case", _timeout)
    submit = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "timeout-code-1"},
    )
    job_id = submit.json()["job_id"]

    assert process_jobs_once() is True

    retry_status = client.get(f"/v1/jobs/{job_id}", headers=admin_headers)
    assert retry_status.status_code == 200
    assert retry_status.json()["status"] == "retrying"
    assert retry_status.json()["last_error_code"] == "timeout"


def test_export_submit_idempotency_returns_same_job(client, admin_headers, reviewer_headers, candidate_headers):
    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Export Idempotency",
            "scenario": "Scenario",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["sql_workspace"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace"],
        },
    )
    case_id = case.json()["id"]

    gen_submit = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "gen-export-idem"},
    )
    _drain_jobs()
    generated = client.get(f"/v1/jobs/{gen_submit.json()['job_id']}/result", headers=admin_headers).json()["result"]
    task_family_id = generated["task_family"]["id"]

    client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "ready"},
    )
    publish_bound(client, task_family_id, headers=reviewer_headers, json=valid_publish_payload())

    session = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={"task_family_id": task_family_id, "candidate_id": "candidate_1"},
    )
    session_id = session.json()["id"]
    client.post(f"/v1/sessions/{session_id}/submit", headers=candidate_headers, json={"final_response": "done"})
    score = enqueue_live_score_job_for_test(session_id)
    _drain_jobs()
    assert client.get(f"/v1/jobs/{score.job_id}/result", headers=reviewer_headers).status_code == 200

    first = client.post(
        "/v1/exports",
        headers={**reviewer_headers, "Idempotency-Key": "export-idem-1"},
        json={"session_id": session_id},
    )
    second = client.post(
        "/v1/exports",
        headers={**reviewer_headers, "Idempotency-Key": "export-idem-1"},
        json={"session_id": session_id},
    )
    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["job_id"] == second.json()["job_id"]


@pytest.mark.parametrize("known_job_type", ["score", "feedback_chat_reply"])
def test_claim_skips_unknown_job_type_without_blocking_later_known_job(client, known_job_type):
    now = datetime.now(timezone.utc)
    unknown_id, known_id = str(uuid4()), str(uuid4())
    with SessionLocal() as db:
        for job_id, job_type, created_at in (
            (unknown_id, "future_job_type", now - timedelta(minutes=1)),
            (known_id, known_job_type, now),
        ):
            db.add(JobRunModel(
                id=job_id, tenant_id="tenant_a", created_by="staff", job_type=job_type,
                target_type="probe", target_id="probe", status="pending", request_payload={},
                created_at=created_at,
            ))
        db.commit()

    with with_principal(worker_principal_for_tenant("tenant_a")):
        claimed = jobs._claim_next_job(worker_id="compatible-worker", now=now)
        assert claimed is not None and claimed[:2] == ("tenant_a", known_id)
        assert jobs._claim_next_job(worker_id="compatible-worker", now=now) is None

    with SessionLocal() as db:
        unknown = db.get(JobRunModel, unknown_id)
        assert unknown.status == "pending"
        assert unknown.attempt_count == 0
        assert unknown.lease_owner is None
        assert unknown.lease_expires_at is None
        known = db.get(JobRunModel, known_id)
        assert known.status == "running"
        assert known.attempt_count == 1
        assert known.lease_owner == "compatible-worker"


def test_running_job_with_unexpired_lease_is_not_reclaimed(client, admin_headers):
    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Lease Guard",
            "scenario": "Scenario",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": [],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["copilot"],
        },
    )
    case_id = case.json()["id"]
    submit = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "lease-guard-1"},
    )
    job_id = submit.json()["job_id"]

    with SessionLocal() as db:
        row = db.get(JobRunModel, job_id)
        assert row is not None
        row.status = "running"
        row.lease_owner = "worker-a"
        row.lease_expires_at = datetime.now(timezone.utc) + timedelta(seconds=120)
        db.commit()

    assert process_jobs_once(worker_id="worker-b") is False


def test_running_job_with_expired_lease_is_reclaimed(client, admin_headers):
    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Lease Reclaim",
            "scenario": "Scenario",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["sql_workspace"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace"],
        },
    )
    case_id = case.json()["id"]
    submit = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "lease-reclaim-1"},
    )
    job_id = submit.json()["job_id"]

    with SessionLocal() as db:
        row = db.get(JobRunModel, job_id)
        assert row is not None
        row.status = "running"
        row.lease_owner = "worker-a"
        expired_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        row.lease_expires_at = expired_at
        db.merge(
            JobDispatchSummaryModel(
                tenant_id="tenant_a",
                pending_count=0,
                running_count=1,
                last_pending_at=None,
                earliest_lease_expires_at=expired_at,
                updated_at=datetime.now(timezone.utc),
            )
        )
        db.commit()

    assert "tenant_a" in list_tenants_with_pending_jobs()
    assert process_jobs_once(worker_id="worker-b") is True
    status = client.get(f"/v1/jobs/{job_id}", headers=admin_headers)
    assert status.status_code == 200
    assert status.json()["status"] == "completed"
