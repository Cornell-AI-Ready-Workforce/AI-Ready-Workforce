"""A superseded email attempt cannot record a delivery failure over a later attempt's send."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.email import EmailDeliveryModel
from app.models.jobs import JobAttemptModel, JobRunModel
from app.repositories.store import store
from app.services.assessment_invites import InviteDeliveryResult, InviteDeliveryRetryableError
from app.services.jobs import process_jobs_once
from test_email_delivery_pipeline import (
    _configure_email,
    _create_participant,
    _queue_assessment_invite,
    _restore_email,
)
from test_resend_webhooks import WEBHOOK_SECRET, _signed_webhook


class _ReclaimDuringSend:
    """Attempt 1 stalls in the provider call past its lease; attempt 2 reclaims the job and sends."""

    def __init__(self, job_id: str) -> None:
        self.job_id = job_id
        self.calls = 0

    def send(self, config, message, *, idempotency_key):
        self.calls += 1
        if self.calls == 2:
            return InviteDeliveryResult(provider_message_id="email_reclaimed")
        with SessionLocal() as db:
            db.get(JobRunModel, self.job_id).lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()
        assert process_jobs_once(worker_id="reclaiming-worker")
        raise InviteDeliveryRetryableError("Resend connection failure", error_class="connection")


def test_superseded_attempt_does_not_fail_a_delivery_that_a_later_attempt_sent(client, admin_headers, monkeypatch):
    _, participant = _create_participant(client, admin_headers)
    previous = _configure_email()
    try:
        queued = _queue_assessment_invite(client, admin_headers, participant["id"])
        with SessionLocal() as db:
            # Attempt 1 is the last attempt, so its retryable failure asks for a terminal write.
            db.get(JobRunModel, queued["job_id"]).max_attempts = 1
            db.commit()
        transport = _ReclaimDuringSend(queued["job_id"])
        monkeypatch.setattr("app.services.send_email_job.get_invite_transport", lambda: transport)
        assert process_jobs_once(worker_id="stalled-worker")
    finally:
        _restore_email(previous)

    assert transport.calls == 2
    with SessionLocal() as db:
        delivery = db.get(EmailDeliveryModel, queued["id"])
        job = db.get(JobRunModel, queued["job_id"])
        assert (delivery.status, delivery.provider_message_id) == ("sent", "email_reclaimed")
        assert delivery.last_error_class is None
        assert (job.status, job.attempt_count) == ("completed", 2)
        attempts = db.scalars(select(JobAttemptModel).where(JobAttemptModel.job_id == queued["job_id"])
                              .order_by(JobAttemptModel.attempt_no)).all()
        assert [(row.attempt_no, row.status, row.error_code) for row in attempts] == [
            (1, "interrupted", "lease_expired"), (2, "completed", None),
        ]
    # The refused attempt records no failure for an email that attempt 2 sent.
    assert not [item for item in store.audit_logs
                if item.get("action") == "send_email_failed" and item.get("resource_id") == queued["id"]]

    monkeypatch.setattr(get_settings(), "resend_webhook_secret", WEBHOOK_SECRET)
    body, headers = _signed_webhook(
        svix_id=f"msg_{uuid4().hex}", event_type="email.delivered", provider_message_id="email_reclaimed",
    )
    assert client.post("/v1/webhooks/resend", content=body, headers=headers).status_code == 200
    with SessionLocal() as db:
        assert db.get(EmailDeliveryModel, queued["id"]).status == "delivered"
