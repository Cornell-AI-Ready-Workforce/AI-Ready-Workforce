from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hmac
import json
import logging
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.request_context import get_request_id
from app.core.security import UserContext
from app.db.router import get_session_for_tenant
from app.db.session import SessionLocal
from app.models.assessments import (
    AssessmentParticipantModel,
)
from app.models.email import (
    EmailDeliveryModel,
)
from app.models.jobs import (
    JobRunModel,
    JobRunStatus,
)
from app.models.identity import (
    OrgInviteModel,
)
from app.schemas.email import EmailDelivery, EmailDeliveryKind, EmailDeliveryStatus
from app.services.assessment_launch_tokens import (
    ASSESSMENT_LAUNCH_TOKEN_PLACEHOLDER,
    derive_assessment_launch_token,
    hash_assessment_launch_token,
)
from app.services.assessment_invites import (
    InviteDeliveryConfigError,
    InviteDeliveryPermanentError,
    is_invite_token_configuration_error,
)
from app.services.job_errors import stored_job_error_detail
from app.services.job_lifecycle import job_attempt_is_current
from app.services.email_operator_errors import (
    operator_safe_email_error_detail,
)
from app.services.org_invite_tokens import (
    ORG_INVITE_TOKEN_PLACEHOLDER,
    derive_org_invite_token,
    hash_org_invite_token,
)


logger = logging.getLogger("aiw.email_deliveries")

EMAIL_TERMINAL_STATUSES = frozenset(
    {"bounced", "failed", "suppressed", "complained"}
)
_BENIGN_STATUS_RANK = {
    "queued": 0,
    "sent": 1,
    "delivery_delayed": 2,
    "delivered": 3,
    "opened": 4,
}


@dataclass(frozen=True)
class DeliverySendPayload:
    delivery_id: UUID
    kind: EmailDeliveryKind
    recipient_email: str
    subject: str
    html_body: str
    text_body: str
    idempotency_key: str
    should_send: bool


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def email_delivery_from_model(row: EmailDeliveryModel) -> EmailDelivery:
    return EmailDelivery(
        id=UUID(row.id),
        tenant_id=row.tenant_id,
        kind=row.kind,
        assessment_participant_id=(
            UUID(row.assessment_participant_id)
            if row.assessment_participant_id
            else None
        ),
        org_invite_id=UUID(row.org_invite_id) if row.org_invite_id else None,
        recipient_email=row.recipient_email,
        status=row.status,
        provider_message_id=row.provider_message_id,
        attempts=row.attempts,
        job_id=UUID(row.job_id) if row.job_id else None,
        last_error_class=row.last_error_class,
        last_error_detail=operator_safe_email_error_detail(
            row.last_error_detail,
            error_class=row.last_error_class,
            terminal=row.status in {
                "bounced",
                "failed",
                "suppressed",
                "complained",
            },
        ),
        queued_at=row.queued_at,
        sent_at=row.sent_at,
        delivered_at=row.delivered_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def apply_delivery_status(
    row: EmailDeliveryModel,
    status: EmailDeliveryStatus,
    *,
    occurred_at: datetime,
) -> bool:
    current = str(row.status)
    if current in EMAIL_TERMINAL_STATUSES:
        return False
    if status in EMAIL_TERMINAL_STATUSES:
        row.status = status
    elif _BENIGN_STATUS_RANK[status] < _BENIGN_STATUS_RANK.get(current, 0):
        return False
    else:
        row.status = status
    if status == "sent" and row.sent_at is None:
        row.sent_at = occurred_at
    if status == "delivered" and row.delivered_at is None:
        row.delivered_at = occurred_at
    row.updated_at = occurred_at
    return True


def stage_email_delivery(
    *,
    db: Session,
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
) -> EmailDeliveryModel:
    if kind == "assessment_invite":
        if assessment_participant_id is None or org_invite_id is not None:
            raise ValueError(
                "assessment_invite delivery requires only assessment_participant_id"
            )
    elif org_invite_id is None or assessment_participant_id is not None:
        raise ValueError("org_invite delivery requires only org_invite_id")

    now = _now()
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
    db.add(job)
    db.flush()
    db.add(delivery)
    return delivery


def log_email_delivery_submitted(row: EmailDelivery) -> None:
    logger.info(
        json.dumps(
            {
                "event": "job_submitted",
                "job_id": (
                    str(row.job_id)
                    if row.job_id is not None
                    else None
                ),
                "tenant_id": row.tenant_id,
                "job_type": "send_email",
                "status": JobRunStatus.PENDING,
                "attempt_count": 0,
                "max_attempts": get_settings().worker_max_attempts_default,
                "delivery_id": str(row.id),
            }
        )
    )


def enqueue_email_delivery(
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
) -> EmailDelivery:
    with get_session_for_tenant(user.tenant_id) as db:
        delivery = stage_email_delivery(
            db=db,
            user=user,
            kind=kind,
            recipient_email=recipient_email,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            reserved_token_hash=reserved_token_hash,
            reserved_token_expires_at=reserved_token_expires_at,
            assessment_participant_id=assessment_participant_id,
            org_invite_id=org_invite_id,
            delivery_id=delivery_id,
        )
        result = email_delivery_from_model(delivery)
        db.commit()
    log_email_delivery_submitted(result)
    return result


def _validate_reserved_token(
    row: EmailDeliveryModel,
    *,
    db,
) -> None:
    if row.kind == "assessment_invite":
        participant = db.get(
            AssessmentParticipantModel,
            row.assessment_participant_id,
        )
        participant_expires_at = (
            _as_utc(participant.launch_expires_at)
            if participant is not None
            and participant.launch_expires_at is not None
            else None
        )
        reserved_expires_at = (
            _as_utc(row.reserved_token_expires_at)
            if row.reserved_token_expires_at is not None
            else None
        )
        valid = (
            participant is not None
            and participant.organization_id == row.tenant_id
            and participant.revoked_at is None
            and participant.session_id is None
            and hmac.compare_digest(
                participant.launch_token_hash,
                row.reserved_token_hash,
            )
            and participant_expires_at is not None
            and reserved_expires_at is not None
            and participant_expires_at == reserved_expires_at
            and participant_expires_at > _now()
        )
    else:
        # Organization invites are identity-plane records. Tenant delivery
        # databases retain only the logical org_invite_id, so workers validate
        # the live token through the shared identity session.
        with SessionLocal() as identity_db:
            invite = identity_db.get(OrgInviteModel, row.org_invite_id)
            invite_expires_at = (
                _as_utc(invite.expires_at)
                if invite is not None
                else None
            )
            reserved_expires_at = (
                _as_utc(row.reserved_token_expires_at)
                if row.reserved_token_expires_at is not None
                else None
            )
            valid = (
                invite is not None
                and invite.organization_id == row.tenant_id
                and invite.status == "pending"
                and invite.revoked_at is None
                and hmac.compare_digest(
                    invite.invite_token_hash,
                    row.reserved_token_hash,
                )
                and invite_expires_at is not None
                and reserved_expires_at is not None
                and invite_expires_at == reserved_expires_at
                and invite_expires_at > _now()
            )
    if not valid:
        raise InviteDeliveryPermanentError(
            "email delivery reserved token is no longer active",
            error_class="reserved_token_invalid",
        )


def begin_delivery_attempt(
    *,
    tenant_id: str,
    delivery_id: UUID,
    job_id: UUID,
    attempt_no: int,
) -> DeliverySendPayload:
    with get_session_for_tenant(tenant_id) as db:
        row = db.scalar(
            select(EmailDeliveryModel)
            .where(EmailDeliveryModel.id == str(delivery_id))
            .where(EmailDeliveryModel.tenant_id == tenant_id)
            .with_for_update()
        )
        if row is None:
            raise InviteDeliveryPermanentError(
                "email delivery not found",
                error_class="delivery_not_found",
            )
        if row.job_id != str(job_id):
            raise InviteDeliveryPermanentError(
                "email delivery job linkage does not match",
                error_class="delivery_job_mismatch",
            )
        if row.provider_message_id and row.status != "queued":
            return DeliverySendPayload(
                delivery_id=delivery_id,
                kind=row.kind,
                recipient_email=row.recipient_email,
                subject=row.subject or "",
                html_body=row.html_body or "",
                text_body=row.text_body or "",
                idempotency_key=row.idempotency_key,
                should_send=False,
            )
        if row.status in EMAIL_TERMINAL_STATUSES:
            raise InviteDeliveryPermanentError(
                f"email delivery is already terminal: {row.status}",
                error_class="delivery_terminal",
            )
        _validate_reserved_token(row, db=db)
        if not row.subject or not row.html_body or not row.text_body:
            raise InviteDeliveryPermanentError(
                "email delivery message payload is incomplete",
                error_class="delivery_payload_invalid",
            )
        html_body = row.html_body
        text_body = row.text_body
        if row.kind == "assessment_invite":
            if (
                row.assessment_participant_id is None
                or html_body.count(
                    ASSESSMENT_LAUNCH_TOKEN_PLACEHOLDER
                )
                != 1
                or text_body.count(
                    ASSESSMENT_LAUNCH_TOKEN_PLACEHOLDER
                )
                != 1
            ):
                raise InviteDeliveryPermanentError(
                    "assessment invite delivery token placeholder is invalid",
                    error_class="delivery_payload_invalid",
                )
            try:
                token = derive_assessment_launch_token(
                    participant_id=UUID(row.assessment_participant_id),
                    delivery_id=UUID(row.id),
                )
            except RuntimeError as exc:
                if not is_invite_token_configuration_error(exc):
                    raise
                raise InviteDeliveryConfigError(str(exc)) from exc
            if not hmac.compare_digest(
                hash_assessment_launch_token(token),
                row.reserved_token_hash,
            ):
                raise InviteDeliveryPermanentError(
                    "assessment invite delivery token cannot be reconstructed",
                    error_class="reserved_token_invalid",
                )
            html_body = html_body.replace(
                ASSESSMENT_LAUNCH_TOKEN_PLACEHOLDER,
                token,
            )
            text_body = text_body.replace(
                ASSESSMENT_LAUNCH_TOKEN_PLACEHOLDER,
                token,
            )
        elif row.kind == "org_invite":
            if (
                row.org_invite_id is None
                or html_body.count(ORG_INVITE_TOKEN_PLACEHOLDER) != 1
                or text_body.count(ORG_INVITE_TOKEN_PLACEHOLDER) != 1
            ):
                raise InviteDeliveryPermanentError(
                    "organization invite delivery token placeholder is invalid",
                    error_class="delivery_payload_invalid",
                )
            try:
                token = derive_org_invite_token(
                    invite_id=UUID(row.org_invite_id),
                    delivery_id=UUID(row.id),
                )
            except RuntimeError as exc:
                if not is_invite_token_configuration_error(exc):
                    raise
                raise InviteDeliveryConfigError(str(exc)) from exc
            if not hmac.compare_digest(
                hash_org_invite_token(token),
                row.reserved_token_hash,
            ):
                raise InviteDeliveryPermanentError(
                    "organization invite delivery token cannot be reconstructed",
                    error_class="reserved_token_invalid",
                )
            html_body = html_body.replace(
                ORG_INVITE_TOKEN_PLACEHOLDER,
                token,
            )
            text_body = text_body.replace(
                ORG_INVITE_TOKEN_PLACEHOLDER,
                token,
            )
        row.attempts = max(int(row.attempts), int(attempt_no))
        row.updated_at = _now()
        db.commit()
        return DeliverySendPayload(
            delivery_id=delivery_id,
            kind=row.kind,
            recipient_email=row.recipient_email,
            subject=row.subject,
            html_body=html_body,
            text_body=text_body,
            idempotency_key=row.idempotency_key,
            should_send=True,
        )


def mark_delivery_sent(
    *,
    tenant_id: str,
    delivery_id: UUID,
    attempt_no: int,
    provider_message_id: str,
) -> EmailDelivery:
    now = _now()
    with get_session_for_tenant(tenant_id) as db:
        row = db.scalar(
            select(EmailDeliveryModel)
            .where(EmailDeliveryModel.id == str(delivery_id))
            .where(EmailDeliveryModel.tenant_id == tenant_id)
            .with_for_update()
        )
        if row is None:
            raise InviteDeliveryPermanentError(
                "email delivery not found",
                error_class="delivery_not_found",
            )
        if (
            row.provider_message_id is not None
            and row.provider_message_id != provider_message_id
        ):
            raise InviteDeliveryPermanentError(
                "email delivery provider message id changed across retries",
                error_class="provider_message_conflict",
            )
        row.provider_message_id = provider_message_id
        row.attempts = max(int(row.attempts), int(attempt_no))
        row.last_error_class = None
        row.last_error_detail = None
        apply_delivery_status(row, "sent", occurred_at=now)
        result = email_delivery_from_model(row)
        db.commit()
        return result


def mark_delivery_failure(
    *,
    tenant_id: str,
    delivery_id: UUID,
    job_id: str,
    attempt_no: int,
    error_class: str,
    error_detail: str,
    terminal: bool,
    lock_job: bool,
    only_if_queued: bool = False,
) -> EmailDelivery | None:
    now = _now()
    with get_session_for_tenant(tenant_id) as db:
        if not job_attempt_is_current(db, tenant_id=tenant_id, job_id=job_id, attempt_no=attempt_no,
                                      write="email_delivery_failure", lock=lock_job):
            return None
        row = db.scalar(
            select(EmailDeliveryModel)
            .where(EmailDeliveryModel.id == str(delivery_id))
            .where(EmailDeliveryModel.tenant_id == tenant_id)
            .with_for_update()
        )
        if row is None:
            raise InviteDeliveryPermanentError("email delivery not found", error_class="delivery_not_found")
        if row.job_id != job_id or (only_if_queued and row.status != "queued"):
            return None
        row.attempts = max(int(row.attempts), int(attempt_no))
        row.last_error_class = error_class
        row.last_error_detail = stored_job_error_detail(error_detail)
        row.updated_at = now
        if terminal:
            apply_delivery_status(row, "failed", occurred_at=now)
        result = email_delivery_from_model(row)
        db.commit()
        return result


def get_email_delivery(
    *,
    tenant_id: str,
    delivery_id: UUID,
) -> EmailDelivery | None:
    with get_session_for_tenant(tenant_id) as db:
        row = db.scalar(
            select(EmailDeliveryModel)
            .where(EmailDeliveryModel.id == str(delivery_id))
            .where(EmailDeliveryModel.tenant_id == tenant_id)
        )
        return email_delivery_from_model(row) if row is not None else None


def list_assessment_email_deliveries_by_participant_ids(
    *,
    tenant_id: str,
    participant_ids: set[UUID],
) -> dict[UUID, list[EmailDelivery]]:
    if not participant_ids:
        return {}
    deliveries_by_participant_id: dict[
        UUID,
        list[EmailDelivery],
    ] = {
        participant_id: []
        for participant_id in participant_ids
    }
    with get_session_for_tenant(tenant_id) as db:
        rows = (
            db.execute(
                select(EmailDeliveryModel)
                .where(EmailDeliveryModel.tenant_id == tenant_id)
                .where(
                    EmailDeliveryModel.assessment_participant_id.in_(
                        [
                            str(participant_id)
                            for participant_id in participant_ids
                        ]
                    )
                )
                .order_by(
                    EmailDeliveryModel.assessment_participant_id,
                    EmailDeliveryModel.created_at.desc(),
                    EmailDeliveryModel.id.desc(),
                )
            )
            .scalars()
            .all()
        )
        for row in rows:
            if row.assessment_participant_id is None:
                continue
            deliveries_by_participant_id[
                UUID(row.assessment_participant_id)
            ].append(email_delivery_from_model(row))
    return deliveries_by_participant_id
