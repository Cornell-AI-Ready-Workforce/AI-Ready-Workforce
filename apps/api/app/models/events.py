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
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.columns import _utc_now


class EventLogModel(Base):
    __tablename__ = "event_logs"
    __table_args__ = (
        Index("ix_event_logs_session_type_position", "session_id", "event_type", "stream_position"),
        # INCLUDE covers the entry filters. An index-only scan checks the heap on pages not marked all-visible.
        Index(
            "ix_event_logs_session_started",
            "tenant_id",
            "session_id",
            "created_at",
            postgresql_include=["producer", "actor", "trust_class"],
            postgresql_where=text("event_type = 'session_started'"),
        ),
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_event_logs_session_tenant",
        ),
        # WS10 A1: ordered, idempotent evidence stream. One contiguous
        # position sequence and one producer-event-id namespace per session.
        UniqueConstraint(
            "tenant_id", "session_id", "stream_position",
            name="uq_event_logs_tenant_session_position",
        ),
        UniqueConstraint(
            "tenant_id", "session_id", "producer_event_id",
            name="uq_event_logs_tenant_session_producer_event",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # WS10 A1 envelope columns.
    stream_position: Mapped[int] = mapped_column(Integer)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    schema_version: Mapped[str] = mapped_column(String(16))
    event_schema_version: Mapped[str] = mapped_column(
        String(16), default="0.3.0", server_default="0.3.0"
    )
    actor: Mapped[str] = mapped_column(String(16))
    producer: Mapped[str] = mapped_column(
        String(64), default="legacy_unknown", server_default="legacy_unknown"
    )
    trust_class: Mapped[str] = mapped_column(
        String(32), default="legacy_unknown", server_default="legacy_unknown"
    )
    producer_event_id: Mapped[str] = mapped_column(String(128))


class PlatformOperatorAuditLogModel(Base):
    """Global append-only audit chain for platform-operator actions."""

    __tablename__ = "platform_operator_audit_logs"
    __table_args__ = (
        UniqueConstraint(
            "prev_hash",
            name="uq_platform_operator_audit_logs_prev_hash",
        ),
        CheckConstraint(
            "outcome IN ('success', 'denied', 'unavailable', 'error')",
            name="ck_platform_operator_audit_logs_outcome",
        ),
        Index(
            "ix_platform_operator_audit_logs_actor_created",
            "actor_subject",
            "created_at",
        ),
        Index(
            "ix_platform_operator_audit_logs_action_created",
            "action",
            "created_at",
        ),
        Index(
            "ix_platform_operator_audit_logs_target_tenant_created",
            "target_tenant_id",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    actor_subject: Mapped[str] = mapped_column(String(255))
    action: Mapped[str] = mapped_column(String(128))
    outcome: Mapped[str] = mapped_column(String(16))
    target_tenant_id: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )
    request_id: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
    )
    prev_hash: Mapped[str] = mapped_column(String(64))
    entry_hash: Mapped[str] = mapped_column(String(64), index=True)
    # The operator API key the row concerns: the key used, created or revoked.
    api_key_id: Mapped[str | None] = mapped_column(String(36), nullable=True)


class AuditLogModel(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        # Tamper-evidence: at most one entry per tenant may chain off a given
        # prev_hash. This makes the hash-chain fork-proof across processes — two
        # concurrent writers cannot both append off the same tail.
        UniqueConstraint("tenant_id", "prev_hash", name="uq_audit_logs_tenant_prev_hash"),
        Index("ix_audit_logs_resource_tenant", "resource_id", "tenant_id"),
        Index("ix_audit_logs_tenant_tail", "tenant_id", "created_at", "id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    actor_role: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    resource_type: Mapped[str] = mapped_column(String(64), index=True)
    resource_id: Mapped[str] = mapped_column(String(100))
    metadata_json: Mapped[dict] = mapped_column("metadata", JSON)
    prev_hash: Mapped[str] = mapped_column(String(64))
    entry_hash: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
