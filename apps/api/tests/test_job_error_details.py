from dataclasses import replace
from datetime import datetime, timezone
import json
import os
import subprocess
import sys
import textwrap
from threading import Event
from uuid import uuid4

import pytest
from pydantic import ValidationError
from pydantic_core import PydanticCustomError
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError

from app.db.session import SessionLocal
from app.models.jobs import JobAttemptModel, JobRunModel
from app.schemas.segment_annotations import SegmentAnnotations
from app.services import evaluation_job_errors, jobs
from app.services.scoring import EvaluatorSchemaInvalid
from app.services.session_segments import parse_segments


MARKER = "PRIVATE_CANDIDATE_CONTENT_407"


@pytest.mark.parametrize("provider_type,status,expected_type", [
    ("rate_limit_exceeded", 429, "rate_limit_exceeded"),
    ("MessageRejected", 400, "MessageRejected"),
    (MARKER + "@example.test", 400, "unknown"),
])
def test_email_provider_diagnostics_keep_safe_codes(provider_type, status, expected_type, caplog):
    from app.services.assessment_invites import InviteDeliveryPermanentError
    from app.services.email_operator_errors import log_email_delivery_attempt_failure
    from app.services.job_errors import job_error_detail, stored_job_error_detail

    error = InviteDeliveryPermanentError(MARKER, provider_status=status, provider_error_type=provider_type)
    expected = (f"error_class=InviteDeliveryPermanentError; provider_status={status}; "
                f"provider_error_type={expected_type}")
    assert job_error_detail(error) == expected
    assert stored_job_error_detail(expected) == expected
    log_email_delivery_attempt_failure(error, request_id="test", tenant_id="tenant_a", job_id="job",
                                       delivery_id="delivery", attempt_count=1)
    payload = json.loads(caplog.records[-1].message)
    assert payload["provider_status"] == status
    assert payload["provider_error_type"] == expected_type
    assert MARKER not in caplog.text


def test_job_diagnostics_keep_registered_leading_code_only():
    code = "variant_skill_invalid"
    from app.services.job_errors import job_error_detail, stored_job_error_detail

    message = code + ":" + MARKER
    expected = f"{code}; error_class=ValueError"
    assert job_error_detail(ValueError(message)) == expected
    assert stored_job_error_detail(expected) == expected
    assert stored_job_error_detail(message) == code


@pytest.mark.parametrize(
    "message,expected",
    [
        (f"segment_message_order_invalid:kind={MARKER}:message_index=1", "segment_message_order_invalid"),
        (f"segment_message_order_invalid:kind=duplicate:message_index={MARKER}", "segment_message_order_invalid"),
        (
            f"segment_span_invalid_or_overlapping:segment_index=1:rule={MARKER}",
            "segment_span_invalid_or_overlapping:segment_index=1",
        ),
        (
            "segment_span_invalid_or_overlapping:segment_index=1:rule=before_previous_end",
            "segment_span_invalid_or_overlapping:segment_index=1:rule=before_previous_end",
        ),
    ],
)
def test_segment_diagnostics_keep_only_known_mismatch_and_span_fields(message, expected):
    from app.services.job_errors import job_error_detail, stored_job_error_detail
    assert job_error_detail(ValueError(message)) == f"{expected}; error_class=ValueError"
    assert stored_job_error_detail(message) == expected


@pytest.mark.parametrize("code,markers", [
    ("hard_cap_exceeded", ""), ("unpriced_provider_receipt", "; provider_"),
])
def test_budget_diagnostics_keep_reason_codes(code, markers):
    from app.services.agent_bundle_ab import BudgetExceededError
    from app.services.job_errors import job_error_detail, stored_job_error_detail

    expected = f"{code}{markers}; error_class=BudgetExceededError"
    assert job_error_detail(BudgetExceededError(code + ":" + MARKER)) == expected
    assert stored_job_error_detail(expected) == expected


@pytest.mark.parametrize("message", [
    "private_candidate_words:" + MARKER,
    "variant_skill_invalid_private_candidate_words:" + MARKER,
    MARKER + ":variant_skill_invalid",
])
def test_job_diagnostics_reject_unregistered_code_tokens(message):
    from app.services.job_errors import job_error_detail, stored_job_error_detail

    assert job_error_detail(ValueError(message)) == "error_class=ValueError"
    assert stored_job_error_detail(message) == ""


@pytest.mark.parametrize("kept,dropped,counts", [
    (12, 3, "; evidence_window_overflow:kept=12,dropped=3"),
    (0, 0, "; evidence_window_overflow:kept=0,dropped=0"),
    (MARKER, 3, ""),
    (12, "5551234567", ""),
    (True, 3, ""),
    (12, -1, ""),
])
def test_evidence_overflow_diagnostics_keep_only_structured_integer_counts(kept, dropped, counts):
    from app.services.job_errors import job_error_detail, stored_job_error_detail
    from app.services.scoring import ScoringEvidenceOverflow

    error = ScoringEvidenceOverflow(kept=kept, dropped=dropped, section=MARKER)
    expected = "scoring_evidence_overflow; error_class=ScoringEvidenceOverflow" + counts
    assert job_error_detail(error) == expected
    assert stored_job_error_detail(expected) == expected
    assert job_error_detail(RuntimeError(str(error))) == "scoring_evidence_overflow; error_class=RuntimeError"


def test_stored_job_details_keep_late_imported_exception_class():
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent("""
            import sys
            import app.main
            from app.services.job_errors import stored_job_error_detail

            assert "app.services.assessment_autorevoke" not in sys.modules
            assert stored_job_error_detail("error_class=ValueError") == "error_class=ValueError"

            from app.services.assessment_autorevoke import AssessmentAutorevokeError

            detail = "assessment_autorevoke_participant_failures; error_class=AssessmentAutorevokeError"
            assert stored_job_error_detail(detail) == detail
        """)],
        env={**os.environ, "PYTHONPATH": "apps/api"},
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr


def test_stored_job_details_replace_unknown_exception_class():
    from app.services.job_errors import stored_job_error_detail

    detail = f"assessment_autorevoke_participant_failures; error_class={MARKER}"
    expected = "assessment_autorevoke_participant_failures; error_class=Exception"
    assert stored_job_error_detail(detail) == expected


@pytest.mark.parametrize("detail,expected", [
    ("parent_score_finalize_failed", "parent_score_finalize_failed"),
    ("webhook verification secret is not configured", "email_check=webhook_secret_missing"),
    ("worker health is degraded: workers=0, stale_leases=2", "workers=0; stale_leases=2"),
])
def test_fixed_diagnostics_do_not_invent_exception_class(detail, expected):
    from app.services.job_errors import stored_job_error_detail

    assert stored_job_error_detail(detail) == expected
    assert stored_job_error_detail(expected) == expected


@pytest.mark.parametrize(
    "index,expected",
    [
        ("0", "0"),
        ("9999", "9999"),
        ("10000", "*"),
        ("１２", "*"),
        pytest.param("9" * 5000, "*", id="oversized-integer"),
    ],
)
def test_historical_validation_paths_keep_only_plausible_list_indices(index, expected):
    from app.services.job_errors import stored_job_error_detail

    assert stored_job_error_detail(f"error_class=ValueError; validation={index}:missing") == (
        f"error_class=ValueError; validation={expected}:missing"
    )


@pytest.mark.parametrize(
    "message,check",
    [
        ("AIW_EMAIL_FROM must contain a valid sender email address", "AIW_EMAIL_FROM_invalid"),
        ("AIW_RESEND_API_KEY is not configured", "AIW_RESEND_API_KEY_missing"),
    ],
)
def test_email_configuration_diagnostics_keep_safe_checks(message, check):
    from app.services.assessment_invites import InviteDeliveryConfigError
    from app.services.job_errors import job_error_detail, stored_job_error_detail

    expected = f"error_class=InviteDeliveryConfigError; email_check={check}"
    assert job_error_detail(InviteDeliveryConfigError(message + ": " + MARKER)) == expected
    assert stored_job_error_detail(expected) == expected


@pytest.mark.parametrize(
    "message,expected",
    [
        ("assessment_invite email template html part is unavailable", "assessment_invite_template_html_unavailable"),
        ("unknown email template:", "template_unknown"),
        (
            "org_invite email template missing variables: expiry",
            "org_invite_template_missing_variables; email_fields=expiry",
        ),
    ],
)
def test_email_render_logs_keep_safe_checks(message, expected, caplog):
    from app.services.email_operator_errors import log_email_message_render_failure
    from app.services.email_templates import EmailTemplateError

    log_email_message_render_failure(EmailTemplateError(message + ", " + MARKER), tenant_id="tenant_a",
                                     operation="send_invite", resource_type="assessment_participant", resource_id="participant")
    payload = json.loads(caplog.records[-1].message)
    assert payload["error_detail"] == f"error_class=EmailTemplateError; email_check={expected}"
    assert MARKER not in caplog.text


def test_email_state_failure_log_keeps_delivery_error(caplog):
    from app.services.assessment_invites import InviteDeliveryPermanentError
    from app.services.email_operator_errors import log_email_delivery_state_update_failure

    log_email_delivery_state_update_failure(
        InviteDeliveryPermanentError(MARKER, error_class="delivery_not_found"), request_id="test",
        tenant_id="tenant_a", job_id="job", delivery_id="delivery", attempt_count=1, terminal=True,
    )
    payload = json.loads(caplog.records[-1].message)
    assert payload["error_detail"] == "error_class=InviteDeliveryPermanentError; delivery_error=delivery_not_found"
    assert MARKER not in caplog.text


def _job(job_type="memory_reindex"):
    now = datetime.now(timezone.utc)
    row = JobRunModel(
        id=str(uuid4()), tenant_id="tenant_a", created_by="tester", job_type=job_type,
        target_type="session", target_id=str(uuid4()), request_payload={},
        status="pending", attempt_count=0, max_attempts=2,
        created_at=now, updated_at=now, next_attempt_at=now,
    )
    with SessionLocal() as db:
        db.add(row)
        db.commit()
        return row.id


def _assert_safe(client, admin_headers, job_id, error_class):
    status = client.get(f"/v1/jobs/{job_id}", headers=admin_headers)
    assert status.status_code == 200
    result = client.get(f"/v1/jobs/{job_id}/result", headers=admin_headers)
    assert result.status_code == 200
    assert MARKER not in status.text + result.text
    assert error_class in status.json()["last_error_detail"]
    with SessionLocal() as db:
        row = db.get(JobRunModel, job_id)
        attempts = db.scalars(select(JobAttemptModel).where(JobAttemptModel.job_id == job_id)).all()
        assert attempts
        for detail in [row.error_detail, *(attempt.error_detail for attempt in attempts)]:
            assert MARKER not in detail
            assert error_class in detail
        assert MARKER not in json.dumps(row.result_payload)
    return status.json()


@pytest.mark.parametrize(
    "error,code,status",
    [
        pytest.param(RuntimeError(MARKER), "internal_error", "retrying", id="error0-internal_error-retrying"),
        pytest.param(
            ValueError(MARKER), "validation_error", "failed_permanent", id="error6-validation_error-failed_permanent"
        ),
        pytest.param(
            EvaluatorSchemaInvalid("budget_exceeded " + MARKER),
            "evaluator_schema_invalid",
            "retrying",
            id="error7-evaluator_schema_invalid-retrying",
        ),
        pytest.param(
            EvaluatorSchemaInvalid("BUDGET_EXCEEDED " + MARKER),
            "evaluator_schema_invalid",
            "failed_permanent",
            id="error8-evaluator_schema_invalid-failed_permanent",
        ),
        pytest.param(
            evaluation_job_errors.ScoringEvidenceOverflow(kept=1, dropped=1, section=MARKER),
            "scoring_evidence_overflow",
            "failed_permanent",
            id="error14-scoring_evidence_overflow-failed_permanent",
        ),
        pytest.param(
            IntegrityError("INSERT INTO job_runs VALUES (%s)", (MARKER,), ValueError(MARKER)),
            "internal_error",
            "retrying",
            id="error16-internal_error-retrying",
        ),
    ],
)
def test_job_failure_details_exclude_exception_messages(client, admin_headers, monkeypatch, error, code, status):
    job_id = _job()

    def fail(_job):
        raise error

    monkeypatch.setitem(jobs.JOB_TYPES, "memory_reindex", replace(jobs.JOB_TYPES["memory_reindex"], run=fail))
    assert jobs.process_jobs_once()
    payload = _assert_safe(client, admin_headers, job_id, type(error).__name__)
    assert payload["error_code"] == code
    assert payload["status"] == status


def test_job_completion_failure_details_exclude_exception_messages(client, admin_headers, monkeypatch):
    job_id = _job()
    monkeypatch.setitem(jobs.JOB_TYPES, "memory_reindex", replace(jobs.JOB_TYPES["memory_reindex"], run=lambda _job: {}))

    def fail_completion(_mapper, _connection, target):
        if target.id == job_id and target.status == "completed":
            raise RuntimeError(MARKER)

    event.listen(JobRunModel, "before_update", fail_completion)
    try:
        assert jobs.process_jobs_once()
    finally:
        event.remove(JobRunModel, "before_update", fail_completion)
    _assert_safe(client, admin_headers, job_id, "RuntimeError")


@pytest.mark.parametrize("wrapped", [False, True], ids=["pydantic", "segment-parser"])
def test_segment_validation_keeps_paths_and_kinds_without_values(client, admin_headers, monkeypatch, caplog, wrapped):
    job_id = _job("annotate_segments")
    monkeypatch.setattr(jobs.logger, "disabled", False)
    caplog.set_level("INFO", logger="aiw.jobs")

    def fail(_job):
        payload = {"messages": [{"message_id": MARKER, "segments": [{
            "span_text": MARKER, "function": MARKER, "attributes": {MARKER: MARKER},
            "depends_on": MARKER, "support_verdict": MARKER, MARKER: MARKER,
        }]}]}
        if wrapped:
            parse_segments(json.dumps(payload), [])
        else:
            SegmentAnnotations.model_validate(payload)

    monkeypatch.setitem(jobs.JOB_TYPES, "annotate_segments", replace(jobs.JOB_TYPES["annotate_segments"], run=fail))
    assert jobs.process_jobs_once()
    payload = _assert_safe(client, admin_headers, job_id, "SegmentValidationError" if wrapped else "ValidationError")
    assert payload["status"] == "retrying"
    assert "messages.0.segments.0.function:literal_error" in payload["error_detail"]
    assert "messages.0.segments.0.depends_on:int_type" in payload["error_detail"]
    assert "extra_forbidden" in payload["error_detail"]
    assert MARKER not in caplog.text


@pytest.mark.parametrize(
    "prefix",
    [
        "material_synthesis_ungrounded:",
        "material_synthesis_persist_missing:",
        "material_synthesis_persist_missing:ai_use_policy",
        "material_synthesis_source_pack_",
    ],
)
def test_sanitized_generation_details_preserve_retry_and_step_rules(client, admin_headers, monkeypatch, prefix):
    job_id = _job("generate")
    message = prefix + MARKER

    def fail(_job):
        raise ValueError(message)

    monkeypatch.setitem(jobs.JOB_TYPES, "generate", replace(jobs.JOB_TYPES["generate"], run=fail))
    assert jobs.process_jobs_once()
    payload = _assert_safe(client, admin_headers, job_id, "ValueError")
    assert payload["last_error_detail"].startswith(prefix)
    permanent = jobs._is_permanent_job_error("generate", "validation_error", message)
    assert payload["status"] == ("failed_permanent" if permanent else "retrying")
    assert payload["failed_step"] == jobs._failed_step_for("generate", "validation_error", message)


@pytest.mark.parametrize("status", ["retrying", "failed_permanent"])
def test_historical_job_details_are_sanitized_on_status_and_result_reads(client, admin_headers, status):
    job_id = _job()
    with SessionLocal() as db:
        row = db.get(JobRunModel, job_id)
        row.status = status
        row.error_code = "internal_error"
        row.error_detail = MARKER
        row.result_payload = {"error_detail": MARKER, "last_error_detail": MARKER}
        db.commit()
    for path in (f"/v1/jobs/{job_id}", f"/v1/jobs/{job_id}/result", f"/v1/jobs?status={status}"):
        response = client.get(path, headers=admin_headers)
        assert response.status_code == 200
        assert MARKER not in response.text


def test_superseded_failure_log_excludes_exception_message(client, monkeypatch, caplog):
    job_id = _job()
    monkeypatch.setattr(jobs.logger, "disabled", False)
    caplog.set_level("INFO", logger="aiw.jobs")

    def fail(job):
        with SessionLocal() as db:
            db.get(JobRunModel, job_id).attempt_count = job.attempt_count + 1
            db.commit()
        raise RuntimeError(MARKER)

    monkeypatch.setitem(jobs.JOB_TYPES, "memory_reindex", replace(jobs.JOB_TYPES["memory_reindex"], run=fail))
    assert jobs.process_jobs_once()
    assert "job_write_skipped_superseded" in caplog.text
    assert "RuntimeError" in caplog.text
    assert MARKER not in caplog.text


def test_lease_failure_log_excludes_exception_message(client, monkeypatch, caplog):
    job_id = _job()
    failed = Event()
    monkeypatch.setattr(jobs.get_settings(), "worker_lease_seconds", 0.03)
    monkeypatch.setattr(jobs.logger, "disabled", False)
    caplog.set_level("INFO", logger="aiw.jobs")

    def fail(_heartbeat):
        failed.set()
        raise RuntimeError(MARKER)

    def execute(_job):
        assert failed.wait(2)
        return {}

    monkeypatch.setattr(jobs._JobLeaseHeartbeat, "_renew_once", fail)
    monkeypatch.setitem(jobs.JOB_TYPES, "memory_reindex", replace(jobs.JOB_TYPES["memory_reindex"], run=execute))
    assert jobs.process_jobs_once()
    assert "job_lease_renewal_failed" in caplog.text
    assert "RuntimeError" in caplog.text
    assert MARKER not in caplog.text
    with SessionLocal() as db:
        assert db.get(JobRunModel, job_id).status == "completed"


@pytest.mark.parametrize("source", ["dynamic-field", "custom-kind"])
def test_validation_diagnostics_exclude_data_defined_fields_and_error_kinds(client, admin_headers, monkeypatch, source):
    from pydantic import create_model

    job_id = _job()

    def fail(_job):
        if source == "dynamic-field":
            create_model("DataDefined", **{MARKER: (list[str], ...)}).model_validate({MARKER: MARKER})
        raise ValidationError.from_exception_data(MARKER, [{
            "type": PydanticCustomError(MARKER, MARKER, {"secret": MARKER}),
            "loc": ("messages", 0, MARKER), "input": MARKER,
        }])

    monkeypatch.setitem(jobs.JOB_TYPES, "memory_reindex", replace(jobs.JOB_TYPES["memory_reindex"], run=fail))
    assert jobs.process_jobs_once()
    payload = _assert_safe(client, admin_headers, job_id, "ValidationError")
    assert "*" in payload["error_detail"]
    assert ("list_type" if source == "dynamic-field" else "unknown") in payload["error_detail"]


@pytest.mark.parametrize(("error", "check", "code"), [
    (ValueError(MARKER), "segment_classification_invalid_output", "validation_error"),
    (RuntimeError(MARKER), "segment_classification_failed", "internal_error"),
])
def test_segment_failure_keeps_its_safe_check(client, admin_headers, monkeypatch, error, check, code):
    from app.services import session_segments

    job_id = _job("annotate_segments")

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(session_segments, "_classify_session_segments", fail)
    assert jobs.process_jobs_once()
    payload = _assert_safe(client, admin_headers, job_id, type(error).__name__)
    assert payload["status"] == "retrying"
    assert payload["error_code"] == code
    assert payload["error_detail"].startswith(check)
