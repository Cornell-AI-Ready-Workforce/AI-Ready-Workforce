from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
from typing import Any, cast
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.core.principal_context import PrincipalContext, with_principal
from app.db.router import get_session_for_tenant
from app.db.session import SessionLocal
from app.models.email import EmailDeliveryEventModel, EmailDeliveryModel
from app.schemas.email import EmailDeliveryStatus
from app.services.email_deliveries import apply_delivery_status


logger = logging.getLogger("aiw.email_webhooks")

RESEND_EVENT_STATUS: dict[str, EmailDeliveryStatus] = {
    "email.delivered": "delivered",
    "email.delivery_delayed": "delivery_delayed",
    "email.bounced": "bounced",
    "email.failed": "failed",
    "email.suppressed": "suppressed",
    "email.opened": "opened",
    "email.complained": "complained",
}


class ResendWebhookPayloadError(ValueError):
    """A signature-valid Resend payload that violates the webhook contract."""


class UnsupportedResendEventType(ValueError):
    """A signature-valid Resend event type the application does not handle."""


@dataclass(frozen=True)
class VerifiedResendWebhookEvent:
    svix_id: str
    event_type: str
    provider_message_id: str
    occurred_at: datetime
    payload: dict[str, Any]


@dataclass(frozen=True)
class PersistedResendWebhookEvent:
    tenant_id: str
    delivery_id: str
    svix_id: str
    event_type: str
    occurred_at: datetime


def _required_text(value: object, *, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ResendWebhookPayloadError(f"{field} is required")
    return value.strip()


def _occurred_at(value: object) -> datetime:
    raw_value = _required_text(value, field="created_at")
    try:
        parsed = datetime.fromisoformat(raw_value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ResendWebhookPayloadError(
            "created_at must be an ISO-8601 timestamp"
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ResendWebhookPayloadError(
            "created_at must include a timezone"
        )
    return parsed.astimezone(timezone.utc)


def parse_verified_resend_event(
    *,
    svix_id: str,
    payload: object,
) -> VerifiedResendWebhookEvent:
    message_id = _required_text(svix_id, field="svix-id")
    if not isinstance(payload, dict):
        raise ResendWebhookPayloadError("payload must be a JSON object")
    occurred_at = _occurred_at(payload.get("created_at"))
    event_type = _required_text(payload.get("type"), field="type")
    if event_type not in RESEND_EVENT_STATUS:
        raise UnsupportedResendEventType(event_type)
    data = payload.get("data")
    if not isinstance(data, dict):
        raise ResendWebhookPayloadError("data must be a JSON object")
    provider_message_id = _required_text(
        data.get("email_id"),
        field="data.email_id",
    )
    return VerifiedResendWebhookEvent(
        svix_id=message_id,
        event_type=event_type,
        provider_message_id=provider_message_id,
        occurred_at=occurred_at,
        payload=cast(dict[str, Any], payload),
    )


def _resolve_delivery_tenant(
    provider_message_id: str,
) -> tuple[str, str] | None:
    """Resolve the tenant through the shared plane's narrow provider-id policy."""

    # All tenants currently use the shared data plane. Isolated-tier delivery
    # lookup will need explicit fan-out before isolated_data supports email.
    with SessionLocal() as db:
        bind = db.get_bind()
        if bind.dialect.name == "postgresql":
            db.execute(
                text(
                    "SELECT set_config("
                    "'app.resend_provider_message_id', :provider_message_id, true"
                    ")"
                ),
                {"provider_message_id": provider_message_id},
            )
        match = db.execute(
            select(
                EmailDeliveryModel.tenant_id,
                EmailDeliveryModel.id,
            ).where(
                EmailDeliveryModel.provider_message_id
                == provider_message_id
            )
        ).one_or_none()
        if match is None:
            return None
        return str(match.tenant_id), str(match.id)


def _log(event: str, **metadata: object) -> None:
    logger.info(json.dumps({"event": event, **metadata}, sort_keys=True))


def persist_resend_webhook_event(
    event: VerifiedResendWebhookEvent,
) -> PersistedResendWebhookEvent | None:
    resolved = _resolve_delivery_tenant(event.provider_message_id)
    if resolved is None:
        _log(
            "unknown_provider_message_id",
            provider_message_id=event.provider_message_id,
            svix_id=event.svix_id,
            event_type=event.event_type,
            tenant_lookup_plane="shared",
        )
        return None

    tenant_id, delivery_id = resolved
    principal = PrincipalContext(
        tenant_id=tenant_id,
        user_id="resend_webhook",
        actor_type="worker",
        roles=(),
    )
    with with_principal(principal):
        with get_session_for_tenant(tenant_id) as db:
            replay = db.scalar(
                select(EmailDeliveryEventModel).where(
                    EmailDeliveryEventModel.svix_id == event.svix_id
                )
            )
            if replay is not None:
                _log(
                    "webhook_replayed",
                    delivery_id=replay.delivery_id,
                    svix_id=event.svix_id,
                )
                return PersistedResendWebhookEvent(
                    tenant_id=replay.tenant_id,
                    delivery_id=replay.delivery_id,
                    svix_id=replay.svix_id,
                    event_type=replay.event_type,
                    occurred_at=replay.occurred_at,
                )

            delivery_event = EmailDeliveryEventModel(
                id=str(uuid4()),
                tenant_id=tenant_id,
                delivery_id=delivery_id,
                event_type=event.event_type,
                occurred_at=event.occurred_at,
                svix_id=event.svix_id,
                payload=event.payload,
                created_at=datetime.now(timezone.utc),
            )
            db.add(delivery_event)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                replay = db.scalar(
                    select(EmailDeliveryEventModel).where(
                        EmailDeliveryEventModel.svix_id == event.svix_id
                    )
                )
                if replay is None:
                    raise
                _log(
                    "webhook_replayed",
                    delivery_id=replay.delivery_id,
                    svix_id=event.svix_id,
                )
                return PersistedResendWebhookEvent(
                    tenant_id=replay.tenant_id,
                    delivery_id=replay.delivery_id,
                    svix_id=replay.svix_id,
                    event_type=replay.event_type,
                    occurred_at=replay.occurred_at,
                )

    _log(
        "webhook_event_persisted",
        delivery_id=delivery_id,
        tenant_id=tenant_id,
        svix_id=event.svix_id,
        event_type=event.event_type,
    )
    return PersistedResendWebhookEvent(
        tenant_id=tenant_id,
        delivery_id=delivery_id,
        svix_id=event.svix_id,
        event_type=event.event_type,
        occurred_at=event.occurred_at,
    )


def process_resend_webhook_event(
    event: PersistedResendWebhookEvent,
) -> None:
    principal = PrincipalContext(
        tenant_id=event.tenant_id,
        user_id="resend_webhook",
        actor_type="worker",
        roles=(),
    )
    with with_principal(principal):
        with get_session_for_tenant(event.tenant_id) as db:
            delivery = db.scalar(
                select(EmailDeliveryModel)
                .where(EmailDeliveryModel.tenant_id == event.tenant_id)
                .where(EmailDeliveryModel.id == event.delivery_id)
                .with_for_update()
            )
            if delivery is None:
                _log(
                    "persisted_delivery_not_found",
                    delivery_id=event.delivery_id,
                    tenant_id=event.tenant_id,
                    svix_id=event.svix_id,
                )
                return
            changed = apply_delivery_status(
                delivery,
                RESEND_EVENT_STATUS[event.event_type],
                occurred_at=event.occurred_at,
            )
            db.commit()

    _log(
        "webhook_processed",
        delivery_id=event.delivery_id,
        tenant_id=event.tenant_id,
        svix_id=event.svix_id,
        event_type=event.event_type,
        status=RESEND_EVENT_STATUS[event.event_type],
        status_changed=changed,
    )
