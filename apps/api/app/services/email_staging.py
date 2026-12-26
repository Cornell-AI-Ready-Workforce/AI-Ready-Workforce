"""Build an email delivery with its send job, and insert both in the caller's transaction."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.request_context import get_request_id
from app.core.security import UserContext
from app.models.email import EmailDeliveryModel
from app.models.jobs import JobRunModel, JobRunStatus
from app.schemas.email import EmailDeliveryKind


def build_email_delivery(
    *,
    user: UserContext,
    kind: EmailDeliveryKind,
    recipient_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    reserved_token_hash: str,
    reserved_token_expires_at: datetime | None,
    assessment_participant_id: UUID | None = None,
    org_invite_id: UUID | None = None,
    delivery_id: UUID | None = None,
    job_id: UUID | None = None,
) -> tuple[JobRunModel, EmailDeliveryModel]:
    if kind == "assessment_invite":
        if assessment_participant_id is None or org_invite_id is not None:
            raise ValueError(
                "assessment_invite delivery requires only assessment_participant_id"
            )
    elif org_invite_id is None or assessment_participant_id is not None:
        raise ValueError("org_invite delivery requires only org_invite_id")

    now = datetime.now(timezone.utc)
    resolved_delivery_id = delivery_id or uuid4()
    resolved_job_id = job_id or uuid4()
    idempotency_key = f"{kind}/{resolved_delivery_id}"
    delivery = EmailDeliveryModel(
        id=str(resolved_delivery_id),
        tenant_id=user.tenant_id,
        kind=kind,
        assessment_participant_id=(
            str(assessment_participant_id)
            if assessment_participant_id is not None
            else None
        ),
        org_invite_id=str(org_invite_id) if org_invite_id is not None else None,
        recipient_email=recipient_email.strip().lower(),
        status="queued",
        provider_message_id=None,
        reserved_token_hash=reserved_token_hash,
        reserved_token_expires_at=reserved_token_expires_at,
        attempts=0,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
        idempotency_key=idempotency_key,
        job_id=str(resolved_job_id),
        last_error_class=None,
        last_error_detail=None,
        queued_at=now,
        sent_at=None,
        delivered_at=None,
        created_at=now,
        updated_at=now,
    )
    request_payload = {"delivery_id": str(resolved_delivery_id)}
    request_id = get_request_id()
    if request_id:
        request_payload["request_id"] = request_id
    max_attempts = get_settings().worker_max_attempts_default
    job = JobRunModel(
        id=str(resolved_job_id),
        tenant_id=user.tenant_id,
        created_by=user.user_id,
        job_type="send_email",
        target_type="email_delivery",
        target_id=str(resolved_delivery_id),
        status=JobRunStatus.PENDING,
        request_payload=request_payload,
        result_payload=None,
        error_code=None,
        error_detail=None,
        attempt_count=0,
        max_attempts=max_attempts,
        idempotency_scope=f"{user.tenant_id}:send_email",
        idempotency_key=idempotency_key,
        created_at=now,
        updated_at=now,
        started_at=None,
        completed_at=None,
        next_attempt_at=now,
        lease_owner=None,
        lease_expires_at=None,
    )
    return job, delivery


def stage_email_deliveries(db: Session, staged: list[tuple[JobRunModel, EmailDeliveryModel]]) -> None:
    """Insert the jobs, then the deliveries that reference them.

    A job insert locks the tenant's job_dispatch_summary row until commit, so stage last in the transaction.
    """
    db.flush()
    db.add_all([job for job, _delivery in staged])
    db.flush()
    db.add_all([delivery for _job, delivery in staged])


def stage_email_delivery(*, db: Session, **fields: Any) -> EmailDeliveryModel:
    job, delivery = build_email_delivery(**fields)
    stage_email_deliveries(db, [(job, delivery)])
    return delivery
