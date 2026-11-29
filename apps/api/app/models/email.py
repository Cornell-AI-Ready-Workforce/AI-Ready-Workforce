from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.columns import _utc_now


class EmailDeliveryModel(Base):
    __tablename__ = "email_deliveries"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "id",
            name="uq_email_deliveries_tenant_id_id",
        ),
        UniqueConstraint(
            "provider_message_id",
            name="uq_email_deliveries_provider_message_id",
        ),
        UniqueConstraint(
            "idempotency_key",
            name="uq_email_deliveries_idempotency_key",
        ),
        UniqueConstraint(
            "job_id",
            name="uq_email_deliveries_job_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "assessment_participant_id"],
            ["assessment_participants.tenant_id", "assessment_participants.id"],
            name="fk_email_deliveries_assessment_participant_tenant",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "job_id"],
            ["job_runs.tenant_id", "job_runs.id"],
            name="fk_email_deliveries_job_tenant",
        ),
        CheckConstraint(
            "kind IN ('assessment_invite', 'org_invite')",
            name="ck_email_deliveries_kind",
        ),
        CheckConstraint(
            "status IN ("
            "'queued', 'sent', 'delivered', 'delivery_delayed', 'bounced', "
            "'failed', 'suppressed', 'opened', 'complained'"
            ")",
            name="ck_email_deliveries_status",
        ),
        CheckConstraint(
            "("
            "kind = 'assessment_invite' "
            "AND assessment_participant_id IS NOT NULL "
            "AND org_invite_id IS NULL"
            ") OR ("
            "kind = 'org_invite' "
            "AND org_invite_id IS NOT NULL "
            "AND assessment_participant_id IS NULL"
            ")",
            name="ck_email_deliveries_target",
        ),
        Index(
            "ix_email_deliveries_tenant_status",
            "tenant_id",
            "status",
        ),
        Index(
            "ix_email_deliveries_tenant_assessment_participant",
            "tenant_id",
            "assessment_participant_id",
        ),
        Index(
            "ix_email_deliveries_tenant_org_invite",
            "tenant_id",
            "org_invite_id",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    assessment_participant_id: Mapped[str | None] = mapped_column(
        String(36),
        nullable=True,
    )
    org_invite_id: Mapped[str | None] = mapped_column(
        String(36),
        nullable=True,
    )
    recipient_email: Mapped[str] = mapped_column(String(255))
    subject: Mapped[str | None] = mapped_column(Text, nullable=True)
    html_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    text_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    provider_message_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    idempotency_key: Mapped[str] = mapped_column(String(255))
    job_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reserved_token_hash: Mapped[str] = mapped_column(String(64))
    reserved_token_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error_class: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    last_error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
    )
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
    )


class EmailDeliveryEventModel(Base):
    __tablename__ = "email_delivery_events"
    __table_args__ = (
        UniqueConstraint(
            "svix_id",
            name="uq_email_delivery_events_svix_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "delivery_id"],
            ["email_deliveries.tenant_id", "email_deliveries.id"],
            name="fk_email_delivery_events_delivery_tenant",
        ),
        Index(
            "ix_email_delivery_events_tenant_delivery_occurred",
            "tenant_id",
            "delivery_id",
            "occurred_at",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    delivery_id: Mapped[str] = mapped_column(String(36), index=True)
    event_type: Mapped[str] = mapped_column(String(64))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    svix_id: Mapped[str] = mapped_column(String(255))
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
    )
