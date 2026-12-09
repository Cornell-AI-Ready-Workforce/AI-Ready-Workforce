from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    column,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.columns import _utc_now


class SessionStatus(StrEnum):
    ACTIVE = "active"
    READY = "ready"
    IN_PROGRESS = "in_progress"
    SUBMITTED = "submitted"
    SCORED = "scored"
    VOID = "void"
    COMPLETED = "completed"


class SessionModel(Base):
    __tablename__ = "sessions"
    __table_args__ = (
        CheckConstraint(column("status").in_([status.value for status in SessionStatus]), name="ck_sessions_status"),
        # Phase 2A.8: composite UNIQUE so child tables (event_logs,
        # score_results, reports, export_runs, deliverables, and oral_responses)
        # can declare
        # composite tenant-aware FKs.
        UniqueConstraint("tenant_id", "id", name="uq_sessions_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "task_family_id"],
            ["task_families.tenant_id", "task_families.id"],
            name="fk_sessions_task_family_tenant",
        ),
        Index("ix_sessions_tenant_task_family", "tenant_id", "task_family_id"),
        Index("ix_sessions_tenant_instrument_case", "tenant_id", "instrument_case_id"),
        CheckConstraint("submit_source IN ('participant', 'timebox', 'autorevoke', 'run_close')", name="ck_sessions_submit_source"),
        Index("ix_sessions_timebox_sweep", "tenant_id", "id", postgresql_where=text(
            "status = 'active' OR (status = 'submitted' AND submit_source IN ('timebox', 'autorevoke'))")),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    task_family_id: Mapped[str] = mapped_column(String(36), index=True)
    candidate_id: Mapped[str] = mapped_column(String(100), index=True)
    status: Mapped[str] = mapped_column(String(32))
    is_preview: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    policy: Mapped[dict] = mapped_column(JSON)
    config_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    instrument_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    instrument_case_id: Mapped[str] = mapped_column(String(36), nullable=False, info={"export": False})
    instrument_case_title: Mapped[str] = mapped_column(String(255), nullable=False, info={"export": False})
    instrument_assessment_format: Mapped[str] = mapped_column(String(64), nullable=False, info={"export": False})
    simulation_spec_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    simulation_spec_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    final_response: Mapped[str | None] = mapped_column(Text, nullable=True)
    submit_source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    feedback_instance_content: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    tool_version_at_decision: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notice_delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    raw_content_purged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SessionSegmentModel(Base):
    __tablename__ = "session_segments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id"], ["sessions.tenant_id", "sessions.id"],
            name="fk_session_segments_session_tenant",
        ),
        Index("ix_session_segments_tenant_id", "tenant_id"),
    )

    tenant_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    message_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    segment_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    classifier_version: Mapped[str] = mapped_column(String(100))
    span_text: Mapped[str] = mapped_column(Text)
    span_start: Mapped[int] = mapped_column(Integer)
    span_end: Mapped[int] = mapped_column(Integer)
    function: Mapped[str] = mapped_column(String(16))
    attributes: Mapped[dict] = mapped_column(JSON)
    depends_on: Mapped[int | None] = mapped_column(Integer, nullable=True)
    support_verdict: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class SessionClassifiedActionModel(Base):
    __tablename__ = "session_classified_actions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id"], ["sessions.tenant_id", "sessions.id"],
            name="fk_session_classified_actions_session_tenant",
        ),
        Index("ix_session_classified_actions_session_version", "tenant_id", "session_id", "classifier_version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    session_id: Mapped[str] = mapped_column(String(36))
    classifier_version: Mapped[str] = mapped_column(String(100))
    covered_from_position: Mapped[int] = mapped_column(Integer)
    covered_to_position: Mapped[int] = mapped_column(Integer)
    request_message_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    entry: Mapped[dict] = mapped_column(JSON)
    rejection_reasons: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class DeliverableModel(Base):
    __tablename__ = "deliverables"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_deliverables_session_tenant",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    part_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    deliverable_type: Mapped[str] = mapped_column(String(64), default="report")
    content_markdown: Mapped[str] = mapped_column(Text)
    content_json: Mapped[dict] = mapped_column(JSON, default=dict)
    embedded_artifacts: Mapped[list] = mapped_column(JSON)
    artifact_manifest: Mapped[dict] = mapped_column(JSON, default=dict)
    raw_content_retained: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class WorkspaceDictationRecordingModel(Base):
    __tablename__ = "workspace_dictation_recordings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_workspace_dictation_recordings_session_tenant",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "status IN ('uploaded', 'transcribed', 'failed')",
            name="ck_workspace_dictation_recordings_status",
        ),
        CheckConstraint(
            "duration_ms > 0 AND size_bytes > 0",
            name="ck_workspace_dictation_recordings_positive_media",
        ),
        CheckConstraint(
            "length(audio_sha256) = 64 AND "
            "(transcript_sha256 IS NULL OR length(transcript_sha256) = 64)",
            name="ck_workspace_dictation_recordings_hashes",
        ),
        CheckConstraint(
            "(audio_retained = true AND audio_bytes IS NOT NULL AND raw_content_purged_at IS NULL) "
            "OR (audio_retained = false AND audio_bytes IS NULL)",
            name="ck_workspace_dictation_recordings_retention",
        ),
    )

    receipt_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    mime_type: Mapped[str] = mapped_column(String(128))
    duration_ms: Mapped[int] = mapped_column(Integer)
    size_bytes: Mapped[int] = mapped_column(Integer)
    audio_sha256: Mapped[str] = mapped_column(String(64))
    transcript_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    transcript_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    provider_request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    audio_retained: Mapped[bool] = mapped_column(Boolean, default=False)
    audio_bytes: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    raw_content_purged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class OralResponseModel(Base):
    __tablename__ = "oral_responses"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_oral_responses_session_tenant",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    question_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    clip_type: Mapped[str] = mapped_column(String(64), index=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    mime_type: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(32), index=True)
    transcript_text: Mapped[str] = mapped_column(Text)
    transcription_model: Mapped[str] = mapped_column(String(128))
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    audio_retained: Mapped[bool] = mapped_column(Boolean, default=False)
    audio_blob_b64: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
