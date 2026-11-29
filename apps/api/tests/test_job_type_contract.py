"""Job seam contract: status, progress, error policy, stages, and redaction.

Run without a database:
AIW_DATABASE_URL=sqlite+pysqlite:///:memory: uv run pytest --noconftest apps/api/tests/test_job_type_contract.py
Expected values preserve the running study contract across handler moves.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from types import SimpleNamespace
from uuid import UUID

import pytest
from psycopg.errors import QueryCanceled
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeoutError

from app.providers.llm_call_context import JobRuntimeExceeded
from app.services import jobs, score_job_lifecycle, send_email_job
from app.services.assessment_invites import (
    InviteDeliveryConfigError,
    InviteDeliveryError,
    InviteDeliveryIdempotencyConflictError,
    InviteDeliveryPermanentError,
    InviteDeliveryRetryableError,
)
from app.services.scoring import EvaluatorSchemaInvalid, ScoringEvidenceOverflow


NOW = datetime(2026, 10, 20, tzinfo=timezone.utc)
JOB_ID = UUID("00000000-0000-0000-0000-000000000001")


def row_for(job_type, status, code="validation_error", detail="case_not_found:PRIVATE_CANDIDATE"):
    return SimpleNamespace(
        id=str(JOB_ID), tenant_id="tenant_a", job_type=job_type, status=status,
        target_type="session", target_id="target", request_payload={"request_id": "request"},
        result_payload={"stage": "summarizing", "private": "PRIVATE_CANDIDATE"},
        error_code=code, error_detail=detail, created_at=NOW, updated_at=NOW,
        started_at=NOW, completed_at=None, next_attempt_at=None, lease_owner=None,
        lease_expires_at=None, attempt_count=1, max_attempts=3,
    )


@pytest.mark.parametrize("job_type", ("score", "annotate_segments"))
def test_score_scope_ignores_other_session_payloads(job_type):
    job = SimpleNamespace(job_type=job_type, request_payload={"session_id": str(JOB_ID)})
    assert score_job_lifecycle._score_job_session_id(job) == (str(JOB_ID) if job_type == "score" else None)


@pytest.mark.parametrize("status,code,current,progress,failed_step", [
    ("pending", "validation_error", "load_session", 0, "load_session"),
    ("running", "internal_error", "evaluate_session", 45, "evaluate_session"),
    ("retrying", "internal_error", "retry_wait", 25, "evaluate_session"),
    ("completed", "internal_error", "persist_report", 100, "evaluate_session"),
    ("failed_permanent", "validation_error", "evaluate_session", 100, "load_session"),
])
def test_job_status_steps_progress_and_candidate_fields(status, code, current, progress, failed_step):
    result = jobs._job_status_from_row(row_for("score", status, code))
    assert result.current_step == current
    assert result.progress == progress
    assert result.failed_step == failed_step
    assert jobs.candidate_job_status(result).model_dump(mode="json") == {
        "job_id": str(JOB_ID), "status": status, "stage": result.stage,
        "progress": progress, "current_step": current, "error_code": code,
    }


@pytest.mark.parametrize("job_type,code,detail,permanent", [
    ("annotate_segments", "validation_error", "", False),
    ("score", "validation_error", "", True),
])
def test_job_specific_retry_policy(job_type, code, detail, permanent):
    assert jobs._is_permanent_job_error(job_type, code, detail) is permanent


@pytest.mark.parametrize("job_type,code,detail,permanent,failed_step", [
    ("generate", "validation_error", "material_synthesis_source_pack_missing", True, "persist_outputs"),
    ("generate", "internal_error", "material_synthesis_persist_missing:", False, "generate_content"),
    ("annotate_segments", "validation_error", "material_synthesis_missing:", False, "queued"),
    ("score", "validation_error", "material_synthesis_missing:", True, "load_session"),
])
def test_generation_quality_and_persist_step_rules(job_type, code, detail, permanent, failed_step):
    assert jobs._is_permanent_job_error(job_type, code, detail) is permanent
    assert jobs._failed_step_for(job_type, code, detail) == failed_step


@pytest.mark.parametrize("error,code", [
    (PermissionError("research_export_sensitive_data"), "research_export_sensitive_data"),
    (PermissionError("research_export_sensitive_data:private"), "policy_blocked"),
    (ValueError("research_export_sensitive_data"), "validation_error"),
    (JobRuntimeExceeded("provider_connection"), "job_runtime_exceeded"),
    (jobs._JobRetryExhaustedError("provider_not_found"), "retry_exhausted"),
    (QueryCanceled("provider_not_found"), "database_timeout"),
    (OperationalError("select 1", {}, RuntimeError("provider_not_found")), "database_timeout"),
    (PoolTimeoutError("provider_not_found"), "database_timeout"),
    (send_email_job._EmailDeliveryStateUpdateRetryableError("not_found"), "email_retryable"),
    (InviteDeliveryConfigError("not_found"), "email_config"),
    (InviteDeliveryIdempotencyConflictError("not_found"), "email_idempotency_conflict"),
    (InviteDeliveryRetryableError("not_found"), "email_retryable"),
    (InviteDeliveryPermanentError("not_found"), "email_permanent"),
    (InviteDeliveryError("unexpected"), "internal_error"),
    (ScoringEvidenceOverflow(kept=2, dropped=1), "scoring_evidence_overflow"),
    (EvaluatorSchemaInvalid("provider_not_found"), "evaluator_schema_invalid"),
    (score_job_lifecycle.ScoringInputUnavailableError("evaluator_final_response_missing"), "internal_error"),
    (score_job_lifecycle.ScoringInputUnavailableError("session_not_found"), "validation_error"),
    (TimeoutError("provider_not_found"), "timeout"),
    (PermissionError("provider_not_found"), "policy_blocked"),
    (ValueError("provider_connection"), "validation_error"),
    *[(RuntimeError(message), code) for message, code in [
        ("NOT_FOUND provider_connection", "validation_error"), ("not_submitted", "validation_error"),
        ("unsupported_job_type", "validation_error"), ("provider_connection", "provider_error"),
        ("service unavailable", "dependency_unavailable"),
        ("dependency", "dependency_unavailable"),
    ]],
],
    ids=[
        'error0-research_export_sensitive_data',
        'error1-policy_blocked',
        'error2-validation_error',
        'error3-job_runtime_exceeded',
        'error4-retry_exhausted',
        'error5-database_timeout',
        'error6-database_timeout',
        'error7-database_timeout',
        'error8-email_retryable',
        'error9-email_config',
        'error10-email_idempotency_conflict',
        'error11-email_retryable',
        'error12-email_permanent',
        'error13-internal_error',
        'error14-scoring_evidence_overflow',
        'error15-evaluator_schema_invalid',
        'error16-internal_error',
        'error17-validation_error',
        'error18-timeout',
        'error19-policy_blocked',
        'error20-validation_error',
        'error21-validation_error',
        'error22-validation_error',
        'error23-validation_error',
        'error26-provider_error',
        'error27-dependency_unavailable',
        'error28-dependency_unavailable',
    ],
)
def test_error_classification_precedence(error, code):
    assert jobs._classify_error(error) == code


@pytest.mark.parametrize("job_type,status,payload,stage", [
    ("score", "pending", {"stage": "summarizing"}, "evaluating"),
    ("score", "retrying", {"stage": "summarizing"}, "evaluating"),
    ("score", "completed", {"stage": "summarizing"}, None),
    ("score", "failed_permanent", {"stage": "summarizing"}, None),
    ("score", "running", {"stage": "summarizing"}, "summarizing"),
    ("score", "running", {"stage": "reviewing"}, "reviewing"),
    ("score", "running", None, "evaluating"),
    ("score", "running", {"stage": "private"}, "evaluating"),
    ("score", "running", {"stage": 1}, "evaluating"),
    ("score", "unknown", {}, None),
    ("generate", "running", {"stage": "summarizing"}, None),
    ("unknown", "running", {"stage": "summarizing"}, None),
],
    ids=[
        'score-pending-payload0-evaluating',
        'score-retrying-payload1-evaluating',
        'score-completed-payload2-None',
        'score-failed_permanent-payload3-None',
        'score-running-payload5-summarizing',
        'score-running-payload6-reviewing',
        'score-running-None-evaluating',
        'score-running-payload8-evaluating',
        'score-running-payload9-evaluating',
        'score-unknown-payload10-None',
        'generate-running-payload11-None',
        'unknown-running-payload12-None',
    ],
)
def test_candidate_stages(job_type, status, payload, stage):
    assert jobs.score_job_stage(job_type=job_type, status=status, result_payload=payload) == stage


@pytest.mark.parametrize("job_type,status,code", [
    ("score", "retrying", "internal_error"),
    ("feedback_chat_reply", "retrying", "internal_error"),
    ("score", "retrying", "database_timeout"),
    ("memory_reindex", "failed_permanent", "internal_error"),
    ("send_email", "retrying", "email_retryable"),
    ("send_email", "failed_permanent", "email_retryable"),
])
def test_log_redaction(job_type, status, code, monkeypatch):
    messages = []
    monkeypatch.setattr(jobs.logger, "info", messages.append)
    detail = "error_class=RuntimeError; PRIVATE_CANDIDATE; " + "x" * 220
    jobs._log_job_event(event="test", job_id="job", tenant_id="tenant", job_type=job_type,
                        status=status, error_code=code, error_detail=detail, request_id="request")
    logged = json.loads(messages[0])
    logged_detail = logged.pop("error_detail")
    if job_type in {"score", "feedback_chat_reply"} and code == "internal_error":
        assert logged_detail is None
    elif job_type == "send_email":
        assert logged_detail and "PRIVATE_CANDIDATE" not in logged_detail and "RuntimeError" not in logged_detail
    else:
        assert logged_detail == detail[:200]
    assert logged == {
        "event": "test", "request_id": "request", "job_id": "job", "tenant_id": "tenant",
        "job_type": job_type, "status": status, "attempt_count": None, "max_attempts": None,
        "error_code": code, "latency_ms": None,
    }


@pytest.mark.parametrize("job_type,status,code,sensitive,current_step", [
    ("generate", "pending", "internal_error", False, "load_case"),
    ("generate", "completed", "internal_error", False, None),
    ("generate", "failed_permanent", "internal_error", False, None),
    ("generate", "completed", "internal_error", True, None),
    ("send_email", "retrying", "email_retryable", True, "retry_wait"),
    *[("send_email", "failed_permanent", code, True, None) for code in (
        "email_config", "email_retryable", "email_permanent", "email_idempotency_conflict", "internal_error",
    )],
    ("research_export", "completed", "internal_error", True, None),
    ("memory_reindex", "running", "internal_error", True, "reindex_memory"),
    ("memory_reindex", "completed", "internal_error", True, None),
])
def test_operator_and_candidate_result_redaction(job_type, status, code, sensitive, current_step, monkeypatch):
    row = row_for(job_type, status, code, "case_not_found:PRIVATE_CANDIDATE")
    row.result_payload = {"error_code": code, "error_detail": row.error_detail,
                          "failed_step": "execute", "private": "PRIVATE_CANDIDATE", "uri": "s3://private/export.zip"}

    @contextmanager
    def session(_tenant):
        yield SimpleNamespace(get=lambda *_args: row)

    monkeypatch.setattr(jobs, "get_session_for_tenant", session)
    result = jobs.get_job_result(JOB_ID, "tenant_a", include_sensitive_generation_output=sensitive).result
    detail = "case_not_found; not_found"
    if job_type == "send_email":
        detail = result["last_error_detail" if status == "retrying" else "error_detail"]
        assert detail and "PRIVATE_CANDIDATE" not in detail and "case_not_found" not in detail
    if current_step is not None:
        expected = {"error_code": "job_not_ready", "error_detail": "Job result not available yet",
                    "last_error_code": code, "last_error_detail": detail, "current_step": current_step}
    else:
        expected = {**row.result_payload, "error_detail": detail}
    if job_type == "research_export":
        expected.pop("uri", None)
    if job_type == "generate" and not sensitive:
        expected = {} if status == "completed" else {
            key: value for key, value in expected.items()
            if key in {"error_code", "last_error_code", "current_step", "failed_step"}
        }
    assert result == expected
    result_status = jobs.get_job_status(JOB_ID, "tenant_a", include_sensitive_generation_output=sensitive)
    if job_type == "generate" and not sensitive:
        detail = None
    assert result_status.error_detail == result_status.last_error_detail == detail
