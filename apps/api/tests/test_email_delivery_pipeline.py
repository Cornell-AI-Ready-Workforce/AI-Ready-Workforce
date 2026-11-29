from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.assessments import (
    AssessmentParticipantModel,
)
from app.models.email import (
    EmailDeliveryModel,
)
from app.models.jobs import (
    JobAttemptModel,
    JobRunModel,
)
from app.services.assessment_invites import (
    InviteDeliveryConfig,
    InviteDeliveryIdempotencyConflictError,
    InviteDeliveryPermanentError,
    InviteDeliveryResult,
    InviteDeliveryRetryableError,
    InviteMessage,
)
from app.services.assessment_runs import revoke_assessment_participant
from app.services.jobs import process_jobs_once
from app.repositories.store import store
from helpers import create_frozen_session


RETRYABLE_OPERATOR_DETAIL = (
    "Email delivery is delayed and will retry automatically."
)
PERMANENT_OPERATOR_DETAIL = (
    "Email delivery failed and will not retry. "
    "Review the invitation details and start a new send after correcting the issue."
)


class _RecordingTransport:
    def __init__(
        self,
        outcomes: list[InviteDeliveryResult | Exception] | None = None,
    ) -> None:
        self.outcomes = list(
            outcomes or [InviteDeliveryResult(provider_message_id="email_123")]
        )
        self.calls: list[
            tuple[InviteDeliveryConfig, InviteMessage, str]
        ] = []

    def send(
        self,
        config: InviteDeliveryConfig,
        message: InviteMessage,
        *,
        idempotency_key: str,
    ) -> InviteDeliveryResult:
        self.calls.append((config, message, idempotency_key))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _configure_email() -> tuple[str | None, str | None, str | None]:
    settings = get_settings()
    previous = (
        settings.resend_api_key,
        settings.email_from,
        settings.app_base_url,
    )
    settings.resend_api_key = "re_test_key"
    settings.email_from = (
        "AI-Ready Workforce <invites@example.test>"
    )
    settings.app_base_url = "https://workforce.example.test"
    return previous


def _restore_email(
    previous: tuple[str | None, str | None, str | None],
) -> None:
    settings = get_settings()
    (
        settings.resend_api_key,
        settings.email_from,
        settings.app_base_url,
    ) = previous


def _create_participant(
    client,
    admin_headers,
) -> tuple[dict[str, Any], dict[str, Any]]:
    seeded_session = create_frozen_session()
    run = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Durable email delivery test",
            "task_family_id": str(seeded_session.task_family_id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert run.status_code == 201
    participant = client.post(
        f"/v1/assessment-runs/{run.json()['id']}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Candidate One",
            "participant_email": "candidate.one@example.test",
        },
    )
    assert participant.status_code == 201
    return run.json(), participant.json()


def _queue_assessment_invite(
    client,
    admin_headers,
    participant_id: str,
) -> dict[str, Any]:
    response = client.post(
        f"/v1/assessment-participants/{participant_id}/send-invite",
        headers=admin_headers,
    )
    assert response.status_code == 202
    payload = response.json()
    assert payload["kind"] == "assessment_invite"
    assert payload["assessment_participant_id"] == participant_id
    assert payload["status"] == "queued"
    assert payload["provider_message_id"] is None
    assert payload["attempts"] == 0
    assert payload["job_id"]
    return payload


def _make_retry_due(job_id: str) -> None:
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        assert job is not None
        assert job.status == "retrying"
        job.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()


def test_email_job_failure_does_not_persist_private_exception_detail(client, admin_headers, monkeypatch):
    _, participant = _create_participant(client, admin_headers)
    marker = "PRIVATE_CANDIDATE_CONTENT_407"
    transport = _RecordingTransport([InviteDeliveryPermanentError(marker)])
    monkeypatch.setattr("app.services.send_email_job.get_invite_transport", lambda: transport)
    previous = _configure_email()
    try:
        queued = _queue_assessment_invite(client, admin_headers, participant["id"])
        assert process_jobs_once()
    finally:
        _restore_email(previous)
    with SessionLocal() as db:
        delivery = db.get(EmailDeliveryModel, queued["id"])
        job = db.get(JobRunModel, queued["job_id"])
        attempt = db.scalar(select(JobAttemptModel).where(JobAttemptModel.job_id == job.id))
        assert job.status == "failed_permanent"
        for detail in (delivery.last_error_detail, job.error_detail, attempt.error_detail):
            assert marker not in detail
            assert "InviteDeliveryPermanentError" in detail
    for path in (f"/v1/jobs/{job.id}", f"/v1/jobs/{job.id}/result"):
        response = client.get(path, headers=admin_headers)
        assert response.status_code == 200
        assert marker not in response.text


def test_send_endpoint_queues_then_worker_transitions_to_sent(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run, participant = _create_participant(client, admin_headers)
    transport = _RecordingTransport()
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )
    previous = _configure_email()
    try:
        queued = _queue_assessment_invite(
            client,
            admin_headers,
            participant["id"],
        )
        assert transport.calls == []
        assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    assert len(transport.calls) == 1
    _config, message, idempotency_key = transport.calls[0]
    assert idempotency_key == f"assessment_invite/{queued['id']}"
    assert message.html_body
    assert message.text_body

    dashboard = client.get(
        f"/v1/assessment-runs/{run['id']}",
        headers=admin_headers,
    )
    assert dashboard.status_code == 200
    read_participant = dashboard.json()["participants"][0]
    assert len(read_participant["email_deliveries"]) == 1
    delivery = read_participant["email_deliveries"][0]
    assert delivery["id"] == queued["id"]
    assert delivery["status"] == "sent"
    assert delivery["provider_message_id"] == "email_123"
    assert delivery["attempts"] == 1
    assert delivery["sent_at"] is not None


def test_ses_send_records_selected_provider_in_delivery_audit(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _run, participant = _create_participant(client, admin_headers)
    transport = _RecordingTransport()
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )
    settings = get_settings()
    monkeypatch.setattr(settings, "email_provider", "ses")
    monkeypatch.setattr(settings, "ses_region", "us-east-1")
    previous = _configure_email()
    monkeypatch.setattr(settings, "resend_api_key", None)
    try:
        queued = _queue_assessment_invite(
            client,
            admin_headers,
            participant["id"],
        )
        assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    assert transport.calls[0][0].provider == "ses"
    queue_audits = [
        item
        for item in store.audit_logs
        if item.get("action") == "send_invite"
        and item.get("resource_id") == queued["id"]
    ]
    assert len(queue_audits) == 1
    assert queue_audits[0]["metadata"]["provider"] == "ses"
    audits = [
        item
        for item in store.audit_logs
        if item.get("action") == "send_email"
        and item.get("resource_id") == queued["id"]
    ]
    assert len(audits) == 1
    assert audits[0]["metadata"]["provider"] == "ses"


def test_dashboard_batches_delivery_reads_and_maps_each_participant(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run, first_participant = _create_participant(client, admin_headers)
    second_response = client.post(
        f"/v1/assessment-runs/{run['id']}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Candidate Two",
            "participant_email": "candidate.two@example.test",
        },
    )
    assert second_response.status_code == 201
    second_participant = second_response.json()

    previous = _configure_email()
    try:
        older_first_delivery = _queue_assessment_invite(
            client,
            admin_headers,
            first_participant["id"],
        )
        newest_first_delivery = _queue_assessment_invite(
            client,
            admin_headers,
            first_participant["id"],
        )
        second_delivery = _queue_assessment_invite(
            client,
            admin_headers,
            second_participant["id"],
        )
    finally:
        _restore_email(previous)

    from app.services import email_deliveries

    delivery_sessions: list[str] = []
    original_get_session = email_deliveries.get_session_for_tenant

    def _count_delivery_session(tenant_id: str):
        delivery_sessions.append(tenant_id)
        return original_get_session(tenant_id)

    monkeypatch.setattr(
        email_deliveries,
        "get_session_for_tenant",
        _count_delivery_session,
    )

    response = client.get(
        f"/v1/assessment-runs/{run['id']}",
        headers=admin_headers,
    )

    assert response.status_code == 200
    participants = {
        item["id"]: item
        for item in response.json()["participants"]
    }
    assert [
        item["id"]
        for item in participants[first_participant["id"]][
            "email_deliveries"
        ]
    ] == [
        newest_first_delivery["id"],
        older_first_delivery["id"],
    ]
    assert [
        item["id"]
        for item in participants[second_participant["id"]][
            "email_deliveries"
        ]
    ] == [second_delivery["id"]]
    assert delivery_sessions == ["tenant_a"]


def test_retryable_429_uses_job_backoff_and_same_idempotency_key(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _run, participant = _create_participant(client, admin_headers)
    transport = _RecordingTransport(
        [
            InviteDeliveryRetryableError(
                "Resend rate_limit_exceeded (HTTP 429)",
                provider_status=429,
                provider_error_type="rate_limit_exceeded",
            ),
            InviteDeliveryResult(provider_message_id="email_after_retry"),
        ]
    )
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )
    previous = _configure_email()
    try:
        queued = _queue_assessment_invite(
            client,
            admin_headers,
            participant["id"],
        )
        assert process_jobs_once() is True
        with SessionLocal() as db:
            after_first = db.get(EmailDeliveryModel, queued["id"])
            job = db.get(JobRunModel, queued["job_id"])
            assert after_first is not None
            assert job is not None
            assert after_first.status == "queued"
            assert after_first.attempts == 1
            assert after_first.last_error_class == "retryable"
            assert (
                after_first.last_error_detail
                == "error_class=InviteDeliveryRetryableError; provider_status=429; provider_error_type=rate_limit_exceeded"
            )
            assert job.status == "retrying"
            assert (
                job.error_detail
                == "error_class=InviteDeliveryRetryableError; provider_status=429; provider_error_type=rate_limit_exceeded"
            )
        retry_status = client.get(
            f"/v1/jobs/{queued['job_id']}",
            headers=admin_headers,
        )
        assert retry_status.status_code == 200
        assert retry_status.json()["error_detail"] == RETRYABLE_OPERATOR_DETAIL
        assert "rate_limit_exceeded" not in retry_status.text
        retry_result = client.get(
            f"/v1/jobs/{queued['job_id']}/result",
            headers=admin_headers,
        )
        assert retry_result.status_code == 200
        assert retry_result.json()["result"] == {
            "error_code": "job_not_ready",
            "error_detail": "Job result not available yet",
            "last_error_code": "email_retryable",
            "last_error_detail": RETRYABLE_OPERATOR_DETAIL,
            "current_step": "retry_wait",
        }
        _make_retry_due(queued["job_id"])
        assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    assert [call[2] for call in transport.calls] == [
        f"assessment_invite/{queued['id']}",
        f"assessment_invite/{queued['id']}",
    ]
    with SessionLocal() as db:
        delivery = db.get(EmailDeliveryModel, queued["id"])
        job = db.get(JobRunModel, queued["job_id"])
        assert delivery is not None
        assert job is not None
        assert delivery.status == "sent"
        assert delivery.provider_message_id == "email_after_retry"
        assert delivery.attempts == 2
        assert delivery.last_error_class is None
        assert job.status == "completed"


@pytest.mark.parametrize(
    "error_class",
    ["retryable", "idempotency_concurrent"],
)
def test_exhausted_retryable_failure_uses_terminal_operator_detail(
    client,
    admin_headers,
    monkeypatch,
    error_class: str,
) -> None:
    run, participant = _create_participant(client, admin_headers)
    transport = _RecordingTransport(
        [
            InviteDeliveryRetryableError(
                f"Resend connection failure attempt {attempt_no}",
                error_class=error_class,
            )
            for attempt_no in range(1, 4)
        ]
    )
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )
    previous = _configure_email()
    try:
        queued = _queue_assessment_invite(
            client,
            admin_headers,
            participant["id"],
        )
        for attempt_no in range(1, 4):
            assert process_jobs_once() is True
            if attempt_no < 3:
                _make_retry_due(queued["job_id"])
    finally:
        _restore_email(previous)

    with SessionLocal() as db:
        delivery = db.get(EmailDeliveryModel, queued["id"])
        job = db.get(JobRunModel, queued["job_id"])
        assert delivery is not None
        assert job is not None
        assert delivery.status == "failed"
        assert delivery.last_error_class == error_class
        assert (
            delivery.last_error_detail
            == "connection; error_class=InviteDeliveryRetryableError"
        )
        assert job.status == "failed_permanent"
        assert job.error_code == "email_retryable"
        assert job.error_detail == "connection; error_class=InviteDeliveryRetryableError"

    dashboard = client.get(
        f"/v1/assessment-runs/{run['id']}",
        headers=admin_headers,
    )
    visible = dashboard.json()["participants"][0]["email_deliveries"][0]
    assert visible["last_error_detail"] == PERMANENT_OPERATOR_DETAIL

    status_response = client.get(
        f"/v1/jobs/{queued['job_id']}",
        headers=admin_headers,
    )
    assert status_response.json()["error_detail"] == PERMANENT_OPERATOR_DETAIL

    result_response = client.get(
        f"/v1/jobs/{queued['job_id']}/result",
        headers=admin_headers,
    )
    assert result_response.json()["result"]["error_detail"] == (
        PERMANENT_OPERATOR_DETAIL
    )


def test_concurrent_idempotency_failure_retries_with_stable_guidance(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _run, participant = _create_participant(client, admin_headers)
    transport = _RecordingTransport(
        [
            InviteDeliveryRetryableError(
                "Resend concurrent_idempotent_requests",
                provider_status=409,
                provider_error_type="concurrent_idempotent_requests",
                error_class="idempotency_concurrent",
            ),
            InviteDeliveryResult(
                provider_message_id="email_after_concurrent_retry"
            ),
        ]
    )
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )
    previous = _configure_email()
    try:
        queued = _queue_assessment_invite(
            client,
            admin_headers,
            participant["id"],
        )
        assert process_jobs_once() is True
        with SessionLocal() as db:
            delivery = db.get(EmailDeliveryModel, queued["id"])
            job = db.get(JobRunModel, queued["job_id"])
            assert delivery is not None
            assert job is not None
            assert delivery.status == "queued"
            assert delivery.last_error_class == "idempotency_concurrent"
            assert (
                delivery.last_error_detail
                == "error_class=InviteDeliveryRetryableError; provider_status=409; provider_error_type=concurrent_idempotent_requests"
            )
            assert job.status == "retrying"
            assert job.error_code == "email_retryable"
            assert (
                job.error_detail
                == "error_class=InviteDeliveryRetryableError; provider_status=409; provider_error_type=concurrent_idempotent_requests"
            )
        _make_retry_due(queued["job_id"])
        assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    with SessionLocal() as db:
        delivery = db.get(EmailDeliveryModel, queued["id"])
        job = db.get(JobRunModel, queued["job_id"])
        assert delivery is not None
        assert job is not None
        assert delivery.status == "sent"
        assert job.status == "completed"


def test_permanent_4xx_marks_delivery_failed_without_retry(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    run, participant = _create_participant(client, admin_headers)
    raw_error_detail = (
        "Resend validation_error (HTTP 422): invalid recipient"
    )
    transport = _RecordingTransport(
        [
            InviteDeliveryPermanentError(
                raw_error_detail,
                provider_status=422,
                provider_error_type="validation_error",
            )
        ]
    )
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )
    previous = _configure_email()
    request_id = "opt-009-permanent-delivery"
    try:
        queued = _queue_assessment_invite(
            client,
            {**admin_headers, "X-Request-ID": request_id},
            participant["id"],
        )
        with caplog.at_level(
            logging.ERROR,
            logger="aiw.email_delivery",
        ):
            assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    assert len(transport.calls) == 1
    with SessionLocal() as db:
        delivery = db.get(EmailDeliveryModel, queued["id"])
        job = db.get(JobRunModel, queued["job_id"])
        attempt = db.scalar(
            select(JobAttemptModel).where(
                JobAttemptModel.job_id == queued["job_id"]
            )
        )
        assert delivery is not None
        assert job is not None
        assert attempt is not None
        assert delivery.status == "failed"
        assert delivery.attempts == 1
        assert delivery.last_error_class == "permanent"
        assert delivery.last_error_detail == "error_class=InviteDeliveryPermanentError; provider_status=422; provider_error_type=validation_error"
        assert job.status == "failed_permanent"
        assert job.error_detail == "error_class=InviteDeliveryPermanentError; provider_status=422; provider_error_type=validation_error"
        assert job.result_payload is not None
        assert job.result_payload["error_detail"] == "error_class=InviteDeliveryPermanentError; provider_status=422; provider_error_type=validation_error"
        assert attempt.error_detail == "error_class=InviteDeliveryPermanentError; provider_status=422; provider_error_type=validation_error"
        assert job.request_payload["request_id"] == request_id

    dashboard = client.get(
        f"/v1/assessment-runs/{run['id']}",
        headers=admin_headers,
    )
    visible = dashboard.json()["participants"][0]["email_deliveries"][0]
    assert visible["status"] == "failed"
    assert visible["last_error_class"] == "permanent"
    assert visible["last_error_detail"] == PERMANENT_OPERATOR_DETAIL
    assert "invalid recipient" not in dashboard.text
    job_response = client.get(
        f"/v1/jobs/{queued['job_id']}",
        headers=admin_headers,
    )
    assert job_response.status_code == 200
    assert job_response.json()["error_detail"] == visible[
        "last_error_detail"
    ]
    assert job_response.json()["last_error_detail"] == visible[
        "last_error_detail"
    ]
    assert job_response.json()["request_id"] == request_id
    assert "invalid recipient" not in job_response.text
    result_response = client.get(
        f"/v1/jobs/{queued['job_id']}/result",
        headers=admin_headers,
    )
    assert result_response.status_code == 200
    assert result_response.json()["request_id"] == request_id
    assert result_response.json()["result"]["error_detail"] == visible[
        "last_error_detail"
    ]
    assert "invalid recipient" not in result_response.text
    log_entries = [
        json.loads(record.getMessage())
        for record in caplog.records
        if '"event": "email_delivery_attempt_failed"'
        in record.getMessage()
    ]
    assert len(log_entries) == 1
    assert log_entries[0]["request_id"] == request_id
    assert log_entries[0]["job_id"] == queued["job_id"]
    assert log_entries[0]["delivery_id"] == queued["id"]
    assert "error_detail" not in log_entries[0]
    assert "invalid recipient" not in caplog.text
    failures = [
        item
        for item in store.audit_logs
        if item.get("action") == "send_email_failed"
        and item.get("resource_id") == queued["id"]
    ]
    assert len(failures) == 1
    assert failures[0]["metadata"] == {
        "attempt": 1,
        "error_class": "permanent",
        "provider": "resend",
        "provider_error_type": "validation_error",
        "provider_status": 422,
        "status": "failed",
    }


def test_failure_audit_write_does_not_replace_typed_delivery_failure(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    _run, participant = _create_participant(client, admin_headers)
    transport = _RecordingTransport(
        [InviteDeliveryPermanentError("provider rejected recipient")]
    )
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )
    previous = _configure_email()
    request_id = "opt-009-worker-audit-failure"
    try:
        queued = _queue_assessment_invite(
            client,
            {**admin_headers, "X-Request-ID": request_id},
            participant["id"],
        )

        def _fail_audit(_entry):
            raise RuntimeError("audit backend unavailable")

        monkeypatch.setattr(
            "app.services.jobs.governance_repository.append_audit_log",
            _fail_audit,
        )
        with caplog.at_level(
            logging.ERROR,
            logger="aiw.email_delivery",
        ):
            assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    with SessionLocal() as db:
        delivery = db.get(EmailDeliveryModel, queued["id"])
        job = db.get(JobRunModel, queued["job_id"])
        attempt = db.scalar(
            select(JobAttemptModel).where(
                JobAttemptModel.job_id == queued["job_id"]
            )
        )
        assert delivery is not None
        assert job is not None
        assert attempt is not None
        assert delivery.status == "failed"
        assert delivery.last_error_class == "permanent"
        assert delivery.last_error_detail == "error_class=InviteDeliveryPermanentError"
        assert job.status == "failed_permanent"
        assert job.error_code == "email_permanent"
        assert job.error_detail == "error_class=InviteDeliveryPermanentError"
        assert job.result_payload == {
            "error_code": "email_permanent",
            "error_detail": "error_class=InviteDeliveryPermanentError",
            "failed_step": "send_provider",
        }
        assert attempt.status == "failed"
        assert attempt.error_code == "email_permanent"
        assert attempt.error_detail == "error_class=InviteDeliveryPermanentError"
    assert not any(
        item.get("action") == "send_email_failed"
        and item.get("resource_id") == queued["id"]
        for item in store.audit_logs
    )
    audit_log_entries = [
        json.loads(record.getMessage())
        for record in caplog.records
        if '"event": "email_delivery_failure_audit_failed"'
        in record.getMessage()
    ]
    assert audit_log_entries == [
        {
            "delivery_id": queued["id"],
            "error_class": "RuntimeError",
            "error_detail": "error_class=RuntimeError",
            "event": "email_delivery_failure_audit_failed",
            "job_id": queued["job_id"],
            "operation": "send_email_failed",
            "request_id": request_id,
            "resource_id": queued["id"],
            "resource_type": "email_delivery",
            "tenant_id": "tenant_a",
        }
    ]


def test_success_audit_write_failure_preserves_sent_delivery_and_completes_job(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    _run, participant = _create_participant(client, admin_headers)
    transport = _RecordingTransport()
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )
    previous = _configure_email()
    request_id = "opt-009-success-audit-failure"
    try:
        queued = _queue_assessment_invite(
            client,
            {**admin_headers, "X-Request-ID": request_id},
            participant["id"],
        )

        def _fail_audit(_entry):
            raise RuntimeError("audit backend unavailable")

        monkeypatch.setattr(
            "app.services.jobs.governance_repository.append_audit_log",
            _fail_audit,
        )
        with caplog.at_level(
            logging.ERROR,
            logger="aiw.email_delivery",
        ):
            assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    with SessionLocal() as db:
        delivery = db.get(EmailDeliveryModel, queued["id"])
        job = db.get(JobRunModel, queued["job_id"])
        attempt = db.scalar(
            select(JobAttemptModel).where(
                JobAttemptModel.job_id == queued["job_id"]
            )
        )
        assert delivery is not None
        assert job is not None
        assert attempt is not None
        assert delivery.status == "sent"
        assert delivery.provider_message_id == "email_123"
        assert job.status == "completed"
        assert job.attempt_count == 1
        assert attempt.status == "completed"
    assert len(transport.calls) == 1
    assert not any(
        item.get("action") == "send_email"
        and item.get("resource_id") == queued["id"]
        for item in store.audit_logs
    )
    audit_log_entries = [
        json.loads(record.getMessage())
        for record in caplog.records
        if '"event": "email_delivery_success_audit_failed"'
        in record.getMessage()
    ]
    assert audit_log_entries == [
        {
            "delivery_id": queued["id"],
            "error_class": "RuntimeError",
            "error_detail": "error_class=RuntimeError",
            "event": "email_delivery_success_audit_failed",
            "job_id": queued["job_id"],
            "operation": "send_email",
            "request_id": request_id,
            "resource_id": queued["id"],
            "resource_type": "email_delivery",
            "tenant_id": "tenant_a",
        }
    ]


def test_unexpected_worker_failure_logs_request_job_and_delivery(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    _run, participant = _create_participant(client, admin_headers)
    previous = _configure_email()
    request_id = "opt-009-unexpected-worker-failure"
    try:
        queued = _queue_assessment_invite(
            client,
            {**admin_headers, "X-Request-ID": request_id},
            participant["id"],
        )

        def _fail_begin(**_kwargs):
            raise RuntimeError("unexpected worker boundary detail")

        monkeypatch.setattr(
            "app.services.send_email_job.begin_delivery_attempt",
            _fail_begin,
        )
        with (
            caplog.at_level(logging.ERROR, logger="aiw.email_delivery"),
            caplog.at_level(logging.INFO, logger="aiw.jobs"),
        ):
            assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    entries = [
        json.loads(record.getMessage())
        for record in caplog.records
        if '"event": "email_delivery_attempt_failed"'
        in record.getMessage()
    ]
    assert entries == [
        {
            "attempt_count": 1,
            "delivery_id": queued["id"],
            "error_class": "RuntimeError",
            "event": "email_delivery_attempt_failed",
            "job_id": queued["job_id"],
            "request_id": request_id,
            "tenant_id": "tenant_a",
        }
    ]
    job_log_entries = [
        json.loads(record.getMessage())
        for record in caplog.records
        if '"event": "job_retry_scheduled"' in record.getMessage()
    ]
    assert len(job_log_entries) == 1
    assert job_log_entries[0]["request_id"] == request_id
    assert job_log_entries[0]["job_id"] == queued["job_id"]
    assert job_log_entries[0]["delivery_id"] == queued["id"]
    assert job_log_entries[0]["error_code"] == "internal_error"
    assert job_log_entries[0]["error_detail"] is None
    assert "unexpected worker boundary detail" not in caplog.text
    with SessionLocal() as db:
        delivery = db.get(EmailDeliveryModel, queued["id"])
        job = db.get(JobRunModel, queued["job_id"])
        assert delivery is not None
        assert job is not None
        assert delivery.status == "queued"
        assert delivery.attempts == 1
        assert delivery.last_error_class == "internal_error"
        assert delivery.last_error_detail == "error_class=RuntimeError"
        assert job.status == "retrying"
        assert job.error_code == "internal_error"
        assert job.error_detail == "error_class=RuntimeError"
    job_response = client.get(
        f"/v1/jobs/{queued['job_id']}",
        headers=admin_headers,
    )
    assert (
        job_response.json()["error_detail"]
        == "Email delivery did not complete. "
        "Use the request ID to investigate the server logs."
    )
    assert "unexpected worker boundary detail" not in job_response.text
    result_response = client.get(
        f"/v1/jobs/{queued['job_id']}/result",
        headers=admin_headers,
    )
    assert result_response.json()["request_id"] == request_id
    assert "unexpected worker boundary detail" not in result_response.text


def test_exhausted_unexpected_worker_failure_marks_delivery_terminal(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run, participant = _create_participant(client, admin_headers)
    transport = _RecordingTransport(
        [
            RuntimeError(f"unexpected adapter failure {attempt_no}")
            for attempt_no in range(1, 4)
        ]
    )
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )
    previous = _configure_email()
    request_id = "opt-009-unexpected-exhausted"
    try:
        queued = _queue_assessment_invite(
            client,
            {**admin_headers, "X-Request-ID": request_id},
            participant["id"],
        )
        for attempt_no in range(1, 4):
            assert process_jobs_once() is True
            if attempt_no < 3:
                _make_retry_due(queued["job_id"])
    finally:
        _restore_email(previous)

    with SessionLocal() as db:
        delivery = db.get(EmailDeliveryModel, queued["id"])
        job = db.get(JobRunModel, queued["job_id"])
        assert delivery is not None
        assert job is not None
        assert delivery.status == "failed"
        assert delivery.attempts == 3
        assert delivery.last_error_class == "internal_error"
        assert delivery.last_error_detail == "error_class=RuntimeError"
        assert job.status == "failed_permanent"
        assert job.error_code == "internal_error"
        assert job.error_detail == "error_class=RuntimeError"

    dashboard = client.get(
        f"/v1/assessment-runs/{run['id']}",
        headers=admin_headers,
    )
    visible = dashboard.json()["participants"][0]["email_deliveries"][0]
    assert visible["status"] == "failed"
    assert visible["last_error_class"] == "internal_error"
    assert (
        visible["last_error_detail"]
        == "Email delivery did not complete. "
        "Use the request ID to investigate the server logs."
    )


def test_idempotency_conflict_is_terminal_across_delivery_and_job(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _run, participant = _create_participant(client, admin_headers)
    transport = _RecordingTransport(
        [
            InviteDeliveryIdempotencyConflictError(
                "Resend idempotency_key_reused (HTTP 409)",
                provider_status=409,
                provider_error_type="idempotency_key_reused",
            )
        ]
    )
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )
    previous = _configure_email()
    request_id = "opt-009-idempotency-conflict"
    try:
        queued = _queue_assessment_invite(
            client,
            {**admin_headers, "X-Request-ID": request_id},
            participant["id"],
        )
        assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    sanitized_error_detail = (
        "error_class=InviteDeliveryIdempotencyConflictError; provider_status=409; "
        "provider_error_type=idempotency_key_reused"
    )
    expected_detail = (
        "Email delivery could not be retried safely. "
        "Review the invitation and start a new send."
    )
    with SessionLocal() as db:
        delivery = db.get(EmailDeliveryModel, queued["id"])
        job = db.get(JobRunModel, queued["job_id"])
        assert delivery is not None
        assert job is not None
        assert delivery.status == "failed"
        assert delivery.last_error_class == "idempotency_conflict"
        assert delivery.last_error_detail == sanitized_error_detail
        assert job.status == "failed_permanent"
        assert job.error_code == "email_idempotency_conflict"
        assert job.error_detail == sanitized_error_detail

    status_response = client.get(
        f"/v1/jobs/{queued['job_id']}",
        headers=admin_headers,
    )
    result_response = client.get(
        f"/v1/jobs/{queued['job_id']}/result",
        headers=admin_headers,
    )
    assert status_response.json()["request_id"] == request_id
    assert status_response.json()["error_detail"] == expected_detail
    assert result_response.json()["request_id"] == request_id
    assert result_response.json()["result"]["error_detail"] == (
        expected_detail
    )


def test_worker_token_secret_failure_is_typed_configuration_failure(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    _run, participant = _create_participant(client, admin_headers)
    transport = _RecordingTransport()
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )
    previous = _configure_email()
    request_id = "opt-009-worker-token-config"
    try:
        queued = _queue_assessment_invite(
            client,
            {**admin_headers, "X-Request-ID": request_id},
            participant["id"],
        )
        monkeypatch.setattr(
            get_settings(),
            "assessment_token_secret",
            "not-64-hex",
        )
        with caplog.at_level(
            logging.ERROR,
            logger="aiw.email_delivery",
        ):
            assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    with SessionLocal() as db:
        delivery = db.get(EmailDeliveryModel, queued["id"])
        job = db.get(JobRunModel, queued["job_id"])
        attempt = db.scalar(
            select(JobAttemptModel).where(
                JobAttemptModel.job_id == queued["job_id"]
            )
        )
        assert delivery is not None
        assert job is not None
        assert attempt is not None
        assert delivery.status == "failed"
        assert delivery.attempts == 1
        assert delivery.last_error_class == "config"
        assert (
            delivery.last_error_detail
            == "error_class=InviteDeliveryConfigError; email_check=assessment_launch_token_secret_invalid"
        )
        assert job.status == "failed_permanent"
        assert job.error_code == "email_config"
        assert job.error_detail == "error_class=InviteDeliveryConfigError; email_check=assessment_launch_token_secret_invalid"
        assert attempt.status == "failed"
        assert attempt.error_code == "email_config"
        assert (
            attempt.error_detail
            == "error_class=InviteDeliveryConfigError; email_check=assessment_launch_token_secret_invalid"
        )
    assert transport.calls == []
    token_log_entries = [
        json.loads(record.getMessage())
        for record in caplog.records
        if '"event": "email_delivery_attempt_failed"'
        in record.getMessage()
    ]
    assert len(token_log_entries) == 1
    assert "error_detail" not in token_log_entries[0]
    assert token_log_entries[0]["request_id"] == request_id
    assert token_log_entries[0]["job_id"] == queued["job_id"]
    assert token_log_entries[0]["delivery_id"] == queued["id"]


def test_already_sent_delivery_replay_does_not_require_current_token_secret(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _run, participant = _create_participant(client, admin_headers)
    transport = _RecordingTransport()
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )
    previous = _configure_email()
    try:
        queued = _queue_assessment_invite(
            client,
            admin_headers,
            participant["id"],
        )
        assert process_jobs_once() is True
        monkeypatch.setattr(
            get_settings(),
            "assessment_token_secret",
            "not-64-hex",
        )
        from app.services.email_deliveries import begin_delivery_attempt

        replay = begin_delivery_attempt(
            tenant_id="tenant_a",
            delivery_id=UUID(queued["id"]),
            job_id=UUID(queued["job_id"]),
            attempt_no=2,
        )
    finally:
        _restore_email(previous)

    assert replay.should_send is False
    assert len(transport.calls) == 1


def test_failure_audit_is_unrecorded_when_delivery_failure_write_fails(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    _run, participant = _create_participant(client, admin_headers)
    transport = _RecordingTransport(
        [InviteDeliveryPermanentError("provider rejected recipient")]
    )
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )

    def _fail_delivery_write(**_kwargs):
        raise InviteDeliveryPermanentError(
            "email delivery not found",
            error_class="delivery_not_found",
        )

    monkeypatch.setattr(
        "app.services.send_email_job.mark_delivery_failure",
        _fail_delivery_write,
    )
    previous = _configure_email()
    request_id = "opt-009-logical-state-write-failure"
    try:
        queued = _queue_assessment_invite(
            client,
            {**admin_headers, "X-Request-ID": request_id},
            participant["id"],
        )
        with caplog.at_level(
            logging.ERROR,
            logger="aiw.email_delivery",
        ):
            assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    failures = [
        item
        for item in store.audit_logs
        if item.get("action") == "send_email_failed"
        and item.get("resource_id") == queued["id"]
    ]
    assert len(failures) == 1
    assert failures[0]["metadata"] == {
        "attempt": 1,
        "error_class": "permanent",
        "failure_record_error_class": "delivery_not_found",
        "provider": "resend",
        "status": "unrecorded",
    }
    state_log_entries = [
        json.loads(record.getMessage())
        for record in caplog.records
        if '"event": "email_delivery_state_update_failed"'
        in record.getMessage()
    ]
    assert state_log_entries == [
        {
            "attempt_count": 1,
            "delivery_id": queued["id"],
            "error_class": "InviteDeliveryPermanentError",
            "error_detail": "error_class=InviteDeliveryPermanentError; delivery_error=delivery_not_found",
            "event": "email_delivery_state_update_failed",
            "job_id": queued["job_id"],
            "request_id": request_id,
            "tenant_id": "tenant_a",
            "terminal": True,
        }
    ]


def test_transient_failure_state_write_retries_until_delivery_and_job_agree(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    _run, participant = _create_participant(client, admin_headers)
    transport = _RecordingTransport(
        [
            InviteDeliveryPermanentError(
                "Resend validation_error (HTTP 422)",
                provider_status=422,
                provider_error_type="validation_error",
            ),
            InviteDeliveryPermanentError(
                "Resend validation_error (HTTP 422)",
                provider_status=422,
                provider_error_type="validation_error",
            ),
        ]
    )
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )

    from app.services import send_email_job

    original_mark_delivery_failure = send_email_job.mark_delivery_failure
    failure_write_calls = 0

    def _fail_first_delivery_write(**kwargs):
        nonlocal failure_write_calls
        failure_write_calls += 1
        if failure_write_calls == 1:
            raise OperationalError(
                "UPDATE email_deliveries",
                {},
                RuntimeError("deadlock detected"),
            )
        return original_mark_delivery_failure(**kwargs)

    monkeypatch.setattr(
        send_email_job,
        "mark_delivery_failure",
        _fail_first_delivery_write,
    )
    previous = _configure_email()
    request_id = "opt-009-transient-state-write"
    try:
        queued = _queue_assessment_invite(
            client,
            {**admin_headers, "X-Request-ID": request_id},
            participant["id"],
        )
        with SessionLocal() as db:
            job = db.get(JobRunModel, queued["job_id"])
            assert job is not None
            job.max_attempts = 1
            db.commit()

        with caplog.at_level(
            logging.ERROR,
            logger="aiw.email_delivery",
        ):
            assert process_jobs_once() is True

        with SessionLocal() as db:
            delivery = db.get(EmailDeliveryModel, queued["id"])
            job = db.get(JobRunModel, queued["job_id"])
            assert delivery is not None
            assert job is not None
            assert delivery.status == "queued"
            assert delivery.attempts == 1
            assert delivery.last_error_class is None
            assert job.status == "retrying"
            assert job.error_code == "email_retryable"
            assert (
                job.error_detail
                == "email_delivery_state_update_unavailable; error_class=_EmailDeliveryStateUpdateRetryableError"
            )
            assert job.attempt_count < job.max_attempts
            assert job.max_attempts == 2
            assert job.request_payload[
                "_delivery_state_retry_granted"
            ] is True

        _make_retry_due(queued["job_id"])
        assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    assert [call[2] for call in transport.calls] == [
        f"assessment_invite/{queued['id']}",
        f"assessment_invite/{queued['id']}",
    ]
    assert transport.calls[0][1] == transport.calls[1][1]
    with SessionLocal() as db:
        delivery = db.get(EmailDeliveryModel, queued["id"])
        job = db.get(JobRunModel, queued["job_id"])
        assert delivery is not None
        assert job is not None
        assert delivery.status == "failed"
        assert delivery.attempts == 2
        assert delivery.last_error_class == "permanent"
        assert (
            delivery.last_error_detail
            == "error_class=InviteDeliveryPermanentError; provider_status=422; provider_error_type=validation_error"
        )
        assert job.status == "failed_permanent"
        assert job.attempt_count == 2
        assert job.max_attempts == 2
        assert job.error_code == "email_permanent"
        assert job.error_detail == "error_class=InviteDeliveryPermanentError; provider_status=422; provider_error_type=validation_error"

    failures = [
        item
        for item in store.audit_logs
        if item.get("action") == "send_email_failed"
        and item.get("resource_id") == queued["id"]
    ]
    assert [item["metadata"] for item in failures] == [
        {
            "attempt": 1,
            "error_class": "permanent",
            "failure_record_error_class": "OperationalError",
            "provider": "resend",
            "provider_error_type": "validation_error",
            "provider_status": 422,
            "status": "unrecorded",
        },
        {
            "attempt": 2,
            "error_class": "permanent",
            "provider": "resend",
            "provider_error_type": "validation_error",
            "provider_status": 422,
            "status": "failed",
        },
    ]

    state_log_entries = [
        json.loads(record.getMessage())
        for record in caplog.records
        if '"event": "email_delivery_state_update_failed"'
        in record.getMessage()
    ]
    assert len(state_log_entries) == 1
    assert state_log_entries[0]["request_id"] == request_id
    assert state_log_entries[0]["job_id"] == queued["job_id"]
    assert state_log_entries[0]["delivery_id"] == queued["id"]
    assert state_log_entries[0]["attempt_count"] == 1
    assert state_log_entries[0]["terminal"] is True
    assert state_log_entries[0]["error_class"] == "OperationalError"
    assert state_log_entries[0]["error_detail"] == "error_class=OperationalError; table=email_deliveries; statement=UPDATE; sqlstate=unknown"


def test_transient_sent_state_write_never_records_provider_success_as_failed(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    _run, participant = _create_participant(client, admin_headers)
    transport = _RecordingTransport(
        [
            InviteDeliveryResult(
                provider_message_id="email_idempotent_success"
            ),
            InviteDeliveryResult(
                provider_message_id="email_idempotent_success"
            ),
        ]
    )
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )

    from app.services import send_email_job

    original_mark_delivery_sent = send_email_job.mark_delivery_sent
    sent_write_calls = 0

    def _fail_first_sent_write(**kwargs):
        nonlocal sent_write_calls
        sent_write_calls += 1
        if sent_write_calls == 1:
            raise OperationalError(
                "UPDATE email_deliveries SET status = 'sent'",
                {},
                RuntimeError("deadlock detected"),
            )
        return original_mark_delivery_sent(**kwargs)

    monkeypatch.setattr(
        send_email_job,
        "mark_delivery_sent",
        _fail_first_sent_write,
    )
    previous = _configure_email()
    request_id = "opt-009-transient-sent-write"
    try:
        queued = _queue_assessment_invite(
            client,
            {**admin_headers, "X-Request-ID": request_id},
            participant["id"],
        )
        with SessionLocal() as db:
            job = db.get(JobRunModel, queued["job_id"])
            assert job is not None
            job.max_attempts = 1
            db.commit()

        with caplog.at_level(
            logging.ERROR,
            logger="aiw.email_delivery",
        ):
            assert process_jobs_once() is True

        with SessionLocal() as db:
            delivery = db.get(EmailDeliveryModel, queued["id"])
            job = db.get(JobRunModel, queued["job_id"])
            assert delivery is not None
            assert job is not None
            assert delivery.status == "queued"
            assert delivery.provider_message_id is None
            assert delivery.last_error_class is None
            assert job.status == "retrying"
            assert job.error_code == "email_retryable"
            assert job.attempt_count == 1
            assert job.max_attempts == 2
            assert job.request_payload[
                "_delivery_state_retry_granted"
            ] is True

        _make_retry_due(queued["job_id"])
        assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    assert [call[2] for call in transport.calls] == [
        f"assessment_invite/{queued['id']}",
        f"assessment_invite/{queued['id']}",
    ]
    assert transport.calls[0][1] == transport.calls[1][1]
    with SessionLocal() as db:
        delivery = db.get(EmailDeliveryModel, queued["id"])
        job = db.get(JobRunModel, queued["job_id"])
        assert delivery is not None
        assert job is not None
        assert delivery.status == "sent"
        assert (
            delivery.provider_message_id
            == "email_idempotent_success"
        )
        assert delivery.attempts == 2
        assert delivery.last_error_class is None
        assert job.status == "completed"
        assert job.attempt_count == 2
        assert job.max_attempts == 2

    failures = [
        item
        for item in store.audit_logs
        if item.get("action") == "send_email_failed"
        and item.get("resource_id") == queued["id"]
    ]
    assert failures == []
    successes = [
        item
        for item in store.audit_logs
        if item.get("action") == "send_email"
        and item.get("resource_id") == queued["id"]
    ]
    assert len(successes) == 1
    assert successes[0]["metadata"]["attempt"] == 2
    assert (
        successes[0]["metadata"]["provider_message_id"]
        == "email_idempotent_success"
    )
    state_log_entries = [
        json.loads(record.getMessage())
        for record in caplog.records
        if '"event": "email_delivery_state_update_failed"'
        in record.getMessage()
    ]
    assert len(state_log_entries) == 1
    assert state_log_entries[0]["request_id"] == request_id
    assert state_log_entries[0]["job_id"] == queued["job_id"]
    assert state_log_entries[0]["delivery_id"] == queued["id"]
    assert state_log_entries[0]["attempt_count"] == 1
    assert state_log_entries[0]["terminal"] is True
    assert state_log_entries[0]["error_class"] == "OperationalError"
    assert state_log_entries[0]["error_detail"] == "error_class=OperationalError; table=email_deliveries; statement=UPDATE; sqlstate=unknown"


def test_sent_state_commit_has_no_fallible_post_commit_read(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _run, participant = _create_participant(client, admin_headers)
    transport = _RecordingTransport()
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )
    previous = _configure_email()
    try:
        queued = _queue_assessment_invite(
            client,
            admin_headers,
            participant["id"],
        )
        with SessionLocal() as db:
            job = db.get(JobRunModel, queued["job_id"])
            assert job is not None
            job.max_attempts = 1
            db.commit()

        original_refresh = Session.refresh
        delivery_refreshes = 0

        def _fail_delivery_refresh(self, instance, *args, **kwargs):
            nonlocal delivery_refreshes
            if isinstance(instance, EmailDeliveryModel):
                delivery_refreshes += 1
                raise OperationalError(
                    "SELECT email_deliveries",
                    {},
                    RuntimeError("connection dropped after commit"),
                )
            return original_refresh(self, instance, *args, **kwargs)

        monkeypatch.setattr(
            Session,
            "refresh",
            _fail_delivery_refresh,
        )
        assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    assert delivery_refreshes == 0
    assert len(transport.calls) == 1
    with SessionLocal() as db:
        delivery = db.get(EmailDeliveryModel, queued["id"])
        job = db.get(JobRunModel, queued["job_id"])
        assert delivery is not None
        assert job is not None
        assert delivery.status == "sent"
        assert delivery.provider_message_id == "email_123"
        assert job.status == "completed"
        assert job.attempt_count == 1
    successes = [
        item
        for item in store.audit_logs
        if item.get("action") == "send_email"
        and item.get("resource_id") == queued["id"]
    ]
    assert len(successes) == 1


def test_assessment_reserved_token_expiry_must_match_delivery(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _run, participant = _create_participant(client, admin_headers)
    transport = _RecordingTransport()
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )
    previous = _configure_email()
    try:
        queued = _queue_assessment_invite(
            client,
            admin_headers,
            participant["id"],
        )
        with SessionLocal() as db:
            participant_row = db.get(
                AssessmentParticipantModel,
                participant["id"],
            )
            assert participant_row is not None
            assert participant_row.launch_expires_at is not None
            participant_row.launch_expires_at = (
                participant_row.launch_expires_at + timedelta(hours=1)
            )
            db.commit()
        assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    assert transport.calls == []
    with SessionLocal() as db:
        delivery = db.get(EmailDeliveryModel, queued["id"])
        assert delivery is not None
        assert delivery.status == "failed"
        assert delivery.last_error_class == "reserved_token_invalid"


def test_expired_assessment_reserved_token_is_not_sent(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _run, participant = _create_participant(client, admin_headers)
    transport = _RecordingTransport()
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )
    previous = _configure_email()
    try:
        queued = _queue_assessment_invite(
            client,
            admin_headers,
            participant["id"],
        )
        expired_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        with SessionLocal() as db:
            participant_row = db.get(
                AssessmentParticipantModel,
                participant["id"],
            )
            delivery = db.get(EmailDeliveryModel, queued["id"])
            assert participant_row is not None
            assert delivery is not None
            participant_row.launch_expires_at = expired_at
            delivery.reserved_token_expires_at = expired_at
            db.commit()
        assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    assert transport.calls == []
    with SessionLocal() as db:
        delivery = db.get(EmailDeliveryModel, queued["id"])
        assert delivery is not None
        assert delivery.status == "failed"
        assert delivery.last_error_class == "reserved_token_invalid"


def test_revoke_during_provider_send_keeps_accurate_sent_record(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run, participant = _create_participant(client, admin_headers)

    class _RevokeDuringSendTransport(_RecordingTransport):
        def send(
            self,
            config: InviteDeliveryConfig,
            message: InviteMessage,
            *,
            idempotency_key: str,
        ) -> InviteDeliveryResult:
            self.calls.append((config, message, idempotency_key))
            revoked, changed = revoke_assessment_participant(
                tenant_id="tenant_a",
                run_id=UUID(run["id"]),
                participant_id=UUID(participant["id"]),
                revoked_by_user_id="admin_1",
                reason="Revoke raced with provider acceptance.",
            )
            assert changed is True
            assert revoked.status == "revoked"
            return InviteDeliveryResult(
                provider_message_id="email_revoke_race"
            )

    transport = _RevokeDuringSendTransport()
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )
    previous = _configure_email()
    try:
        queued = _queue_assessment_invite(
            client,
            admin_headers,
            participant["id"],
        )
        assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    with SessionLocal() as db:
        delivery = db.scalar(
            select(EmailDeliveryModel).where(
                EmailDeliveryModel.id == queued["id"]
            )
        )
        job = db.get(JobRunModel, queued["job_id"])
        assert delivery is not None
        assert job is not None
        assert delivery.status == "sent"
        assert delivery.provider_message_id == "email_revoke_race"
        assert delivery.attempts == 1
        assert job.status == "completed"

    emailed_token = (
        transport.calls[0][1]
        .text_body.split("?token=", 1)[1]
        .splitlines()[0]
    )
    launch = client.post(
        "/v1/assessment-launch",
        json={"token": emailed_token},
    )
    assert launch.status_code == 404
