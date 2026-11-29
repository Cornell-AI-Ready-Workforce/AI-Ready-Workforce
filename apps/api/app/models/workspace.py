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

from app.content.formats.spec import STORED_FORMATS
from app.db.base import Base
from app.models.columns import _utc_now


class CandidateWorkspaceArtifactModel(Base):
    __tablename__ = "candidate_workspace_artifacts"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "artifact_id",
            name="uq_candidate_workspace_artifacts_tenant_artifact",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_candidate_workspace_artifacts_session_tenant",
        ),
        Index("ix_candidate_workspace_artifacts_session", "tenant_id", "session_id"),
    )

    artifact_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100))
    session_id: Mapped[str] = mapped_column(String(36))
    artifact_type: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), default="active")
    latest_revision_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_by_actor: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class CandidateWorkspaceArtifactRevisionModel(Base):
    __tablename__ = "candidate_workspace_artifact_revisions"
    __table_args__ = (
        CheckConstraint(
            "created_by_actor IN ('candidate', 'assistant', 'system')",
            name="ck_candidate_workspace_revision_actor",
        ),
        CheckConstraint(
            "creation_reason IN ('candidate_save', 'candidate_restore', 'changeset_apply', 'system_seed', 'import')",
            name="ck_candidate_workspace_revision_creation_reason",
        ),
        CheckConstraint(
            "(creation_reason IN ('candidate_save', 'candidate_restore') AND created_by_actor = 'candidate' "
            "AND created_by_subject IS NOT NULL AND client_save_id IS NOT NULL "
            "AND created_from_changeset_id IS NULL) OR "
            "(creation_reason = 'changeset_apply' AND created_by_actor = 'assistant' "
            "AND created_by_subject IS NULL AND client_save_id IS NULL "
            "AND created_from_changeset_id IS NOT NULL) OR "
            "(creation_reason IN ('system_seed', 'import') "
            "AND created_by_subject IS NULL AND client_save_id IS NULL "
            "AND created_from_changeset_id IS NULL)",
            name="ck_candidate_workspace_revision_attribution",
        ),
        CheckConstraint(
            "format IN (" + ", ".join(f"'{name}'" for name in STORED_FORMATS) + ")",
            name="ck_candidate_workspace_revision_format",
        ),
        UniqueConstraint(
            "tenant_id",
            "session_id",
            "client_save_id",
            name="uq_candidate_workspace_revision_client_save",
        ),
        UniqueConstraint(
            "tenant_id",
            "artifact_id",
            "revision_number",
            name="uq_candidate_workspace_revision_number",
        ),
        UniqueConstraint(
            "tenant_id",
            "session_id",
            "artifact_id",
            "revision_id",
            name="uq_candidate_workspace_revision_lineage",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "session_id", "artifact_id", "parent_revision_id"],
            [
                "candidate_workspace_artifact_revisions.tenant_id",
                "candidate_workspace_artifact_revisions.session_id",
                "candidate_workspace_artifact_revisions.artifact_id",
                "candidate_workspace_artifact_revisions.revision_id",
            ],
            name="fk_candidate_workspace_revision_parent",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "artifact_id"],
            ["candidate_workspace_artifacts.tenant_id", "candidate_workspace_artifacts.artifact_id"],
            name="fk_candidate_workspace_revisions_artifact",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_candidate_workspace_revisions_session_tenant",
        ),
        Index("ix_candidate_workspace_revisions_artifact", "artifact_id", "revision_number"),
        Index("ix_candidate_workspace_revisions_session", "tenant_id", "session_id"),
    )

    revision_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100))
    session_id: Mapped[str] = mapped_column(String(36))
    artifact_id: Mapped[str] = mapped_column(String(36))
    parent_revision_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    revision_number: Mapped[int] = mapped_column(Integer)
    content: Mapped[dict | list | str | int | float | bool | None] = mapped_column(JSON)
    content_hash: Mapped[str] = mapped_column(String(64))
    metadata_json: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    created_by_actor: Mapped[str] = mapped_column(String(32))
    created_by_subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    creation_reason: Mapped[str] = mapped_column(String(32))
    created_from_changeset_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    client_save_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    content_purged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # The resolved format (app/content/formats), written with the row; a purge keeps it.
    # NULL only for a row an older image wrote before the revision-format replay.
    format: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class CandidateWorkspaceStagedOutputModel(Base):
    __tablename__ = "candidate_workspace_staged_outputs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_candidate_workspace_staged_outputs_session_tenant",
        ),
        Index("ix_candidate_workspace_staged_outputs_session", "tenant_id", "session_id"),
    )

    staged_output_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100))
    session_id: Mapped[str] = mapped_column(String(36))
    output_type: Mapped[str] = mapped_column(String(64))
    content: Mapped[dict | list | str | int | float | bool | None] = mapped_column(JSON)
    metadata_json: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    status: Mapped[str] = mapped_column(String(32), default="staged")
    created_by_actor: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class CandidateWorkspaceChangeSetModel(Base):
    __tablename__ = "candidate_workspace_change_sets"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_candidate_workspace_change_sets_session_tenant",
        ),
        Index("ix_candidate_workspace_change_sets_session_status", "tenant_id", "session_id", "status"),
    )

    changeset_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100))
    session_id: Mapped[str] = mapped_column(String(36))
    status: Mapped[str] = mapped_column(String(32))
    summary: Mapped[str] = mapped_column(Text)
    rationale: Mapped[str] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    operations: Mapped[list] = mapped_column(JSON)
    created_by_actor: Mapped[str] = mapped_column(String(32), default="assistant")
    supersedes_changeset_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    apply_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CandidateWorkspaceMessageModel(Base):
    __tablename__ = "candidate_workspace_messages"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "session_id",
            "message_id",
            name="uq_candidate_workspace_messages_tenant_session_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_candidate_workspace_messages_session_tenant",
        ),
        Index(
            "ix_candidate_workspace_messages_session_seq",
            "tenant_id",
            "session_id",
            "seq",
            unique=True,
        ),
    )

    message_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100))
    session_id: Mapped[str] = mapped_column(String(36))
    role: Mapped[str] = mapped_column(String(16))
    body: Mapped[str] = mapped_column(Text)
    metadata_json: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    seq: Mapped[int] = mapped_column(Integer)
    created_by_actor: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class CandidateWorkspaceContextItemModel(Base):
    __tablename__ = "candidate_workspace_context_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_workspace_context_items_session_tenant",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "session_id", "consumed_by_request_message_id"],
            [
                "candidate_workspace_messages.tenant_id",
                "candidate_workspace_messages.session_id",
                "candidate_workspace_messages.message_id",
            ],
            name="fk_workspace_context_items_consumed_message",
        ),
        CheckConstraint(
            "source_kind IN ('artifact_revision', 'assistant_message')",
            name="ck_workspace_context_items_source_kind",
        ),
        CheckConstraint(
            "(source_kind = 'artifact_revision' AND source_revision_id IS NOT NULL) "
            "OR (source_kind = 'assistant_message' AND source_revision_id IS NULL)",
            name="ck_workspace_context_items_revision_shape",
        ),
        CheckConstraint(
            "NOT (removed_at IS NOT NULL AND consumed_by_request_message_id IS NOT NULL)",
            name="ck_workspace_context_items_terminal_state",
        ),
        Index(
            "ix_workspace_context_items_session_pending",
            "tenant_id",
            "session_id",
            "created_at",
        ),
    )

    tenant_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    context_item_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(36))
    created_by_subject: Mapped[str] = mapped_column(String(255))
    source_kind: Mapped[str] = mapped_column(String(32))
    source_id: Mapped[str] = mapped_column(String(100))
    source_revision_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    source_content_hash: Mapped[str] = mapped_column(String(64))
    segments: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consumed_by_request_message_id: Mapped[str | None] = mapped_column(
        String(36), nullable=True
    )


class CandidateWorkspaceToolInvocationModel(Base):
    __tablename__ = "candidate_workspace_tool_invocations"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "assistant_turn_id",
            "step_index",
            name="uq_workspace_tool_invocations_turn_step",
        ),
        # No unique constraint over provider_tool_call_id: unbounded Gemini
        # ids exceed the btree index-row cap. Identity is the deterministic
        # uuid5 invocation_id plus the turn/step constraint above; provider-
        # call dedupe is enforced in the assistant-turn service.
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_workspace_tool_invocations_session_tenant",
        ),
        CheckConstraint(
            "status IN ('requested', 'completed', 'failed')",
            name="ck_workspace_tool_invocations_status",
        ),
        CheckConstraint(
            "(status = 'requested' AND result IS NULL "
            "AND result_sha256 IS NULL AND error_code IS NULL "
            "AND completed_at IS NULL) OR "
            "(status = 'completed' AND result IS NOT NULL "
            "AND result_sha256 IS NOT NULL AND length(result_sha256) = 64 "
            "AND error_code IS NULL AND completed_at IS NOT NULL) OR "
            "(status = 'failed' AND result IS NULL "
            "AND result_sha256 IS NULL AND error_code IS NOT NULL "
            "AND completed_at IS NOT NULL)",
            name="ck_workspace_tool_invocations_state",
        ),
        CheckConstraint(
            "step_index >= 0",
            name="ck_workspace_tool_invocations_step_index",
        ),
        Index(
            "ix_workspace_tool_invocations_session_turn",
            "tenant_id",
            "session_id",
            "assistant_turn_id",
            "step_index",
        ),
    )

    invocation_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100))
    session_id: Mapped[str] = mapped_column(String(36))
    assistant_turn_id: Mapped[str] = mapped_column(String(36))
    request_message_id: Mapped[str] = mapped_column(String(36))
    step_index: Mapped[int] = mapped_column(Integer)
    # Unbounded: Gemini tool-call ids carry a base64 thought-signature blob
    # (call_N__thought__<blob>) that overflows any varchar cap.
    provider_tool_call_id: Mapped[str] = mapped_column(Text)
    tool_name: Mapped[str] = mapped_column(String(64))
    arguments: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="requested")
    result: Mapped[dict | None] = mapped_column(
        JSON(none_as_null=True),
        nullable=True,
    )
    result_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
