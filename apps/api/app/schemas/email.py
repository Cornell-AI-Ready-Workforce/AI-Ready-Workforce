from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import (
    BaseModel,
)
from app.schemas.common import organization_id_field


EmailDeliveryKind = Literal["assessment_invite", "org_invite"]


EmailDeliveryStatus = Literal[
    "queued",
    "sent",
    "delivered",
    "delivery_delayed",
    "bounced",
    "failed",
    "suppressed",
    "opened",
    "complained",
]


class EmailDeliveryReadinessStatus(StrEnum):
    UNCONFIGURED = "unconfigured"
    DEGRADED = "degraded"
    HEALTHY = "healthy"


class EmailDeliveryReadinessCheck(StrEnum):
    READY = "ready"
    UNAVAILABLE = "unavailable"
    NOT_APPLICABLE = "not_applicable"


class EmailDeliveryReadinessChecks(BaseModel):
    transport: EmailDeliveryReadinessCheck
    webhook: EmailDeliveryReadinessCheck
    worker: EmailDeliveryReadinessCheck


class EmailDeliveryReadinessResponse(BaseModel):
    status: EmailDeliveryReadinessStatus
    checks: EmailDeliveryReadinessChecks
    check_reasons: dict[str, str] | None = None
    request_id: str
    checked_at: datetime


class EmailDelivery(BaseModel):
    id: UUID
    tenant_id: str = organization_id_field()
    kind: EmailDeliveryKind
    assessment_participant_id: UUID | None = None
    org_invite_id: UUID | None = None
    recipient_email: str
    status: EmailDeliveryStatus
    provider_message_id: str | None = None
    attempts: int = 0
    job_id: UUID | None = None
    last_error_class: str | None = None
    last_error_detail: str | None = None
    queued_at: datetime
    sent_at: datetime | None = None
    delivered_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class EmailOperatorErrorResponse(BaseModel):
    detail: str
    error_code: str
    error_detail: str
    request_id: str
