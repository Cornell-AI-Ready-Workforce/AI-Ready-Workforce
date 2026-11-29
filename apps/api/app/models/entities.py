from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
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
from app.models.score_reports import ReportModel, ScoreResultModel  # noqa: F401


from app.models.score_runs import ScoreRunModel  # noqa: F401

class EmployerSessionViewModel(Base):
    __tablename__ = "employer_session_views"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_employer_session_views_session_tenant",
        ),
    )

    session_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    payload: Mapped[dict] = mapped_column(JSON)
    projection_version: Mapped[str] = mapped_column(String(32))
    stream_position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class HumanReviewModel(Base):
    __tablename__ = "human_reviews"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_human_reviews_session_tenant",
        ),
        Index("ix_human_reviews_tenant_session", "tenant_id", "session_id"),
        Index("ix_human_reviews_tenant_reviewer", "tenant_id", "reviewer_id"),
    )

    session_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    notes_markdown: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    tags: Mapped[list] = mapped_column(JSON, default=list)
    override_overall_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    dimension_overrides: Mapped[dict] = mapped_column(JSON, default=dict)
    reviewer_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    tool_version_at_decision: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notice_delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class AppealRequestModel(Base):
    __tablename__ = "appeal_requests"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_appeal_requests_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_appeal_requests_session_tenant",
        ),
        Index("ix_appeal_requests_tenant_session", "tenant_id", "session_id"),
        Index("ix_appeal_requests_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    candidate_id: Mapped[str] = mapped_column(String(100), index=True)
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="submitted")
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class EvidencePacketModel(Base):
    __tablename__ = "evidence_packets"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_evidence_packets_session_tenant",
        ),
        Index("ix_evidence_packets_tenant_session", "tenant_id", "session_id"),
    )

    packet_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    schema_version: Mapped[str] = mapped_column(String(32))
    continuity_ids: Mapped[dict] = mapped_column(JSON)
    packet: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class RedTeamRunModel(Base):
    __tablename__ = "redteam_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    target_type: Mapped[str] = mapped_column(String(64))
    target_id: Mapped[str] = mapped_column(String(36))
    status: Mapped[str] = mapped_column(String(32))
    created_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    submitted_job_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    evidence_refs: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    findings: Mapped[list] = mapped_column(JSON)


class ReviewQueueModel(Base):
    __tablename__ = "review_queue"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_review_queue_session_tenant",
        ),
        Index("ix_review_queue_tenant_session", "tenant_id", "session_id"),
    )

    session_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    reason: Mapped[str] = mapped_column(String(255))
    created_by: Mapped[str] = mapped_column(String(100))
    reviewer_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolution: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SubmissionReviewModel(Base):
    __tablename__ = "submission_reviews"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_submission_reviews_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "session_id",
            "reviewer_id",
            name="uq_submission_reviews_tenant_session_reviewer",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_submission_reviews_session_tenant",
        ),
        Index("ix_submission_reviews_tenant_session", "tenant_id", "session_id"),
        Index("ix_submission_reviews_tenant_reviewer", "tenant_id", "reviewer_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    reviewer_id: Mapped[str] = mapped_column(String(100), index=True)
    review_mode: Mapped[str] = mapped_column(String(32), default="assisted_review")
    decision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reviewer_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    blindness_receipt: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    dimension_scores: Mapped[list] = mapped_column(JSON)
    composite_score: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class CalibrationCohortModel(Base):
    __tablename__ = "calibration_cohorts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "cohort_id", name="uq_calibration_cohorts_tenant_cohort"),
        Index("ix_calibration_cohorts_tenant_cohort", "tenant_id", "cohort_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    cohort_id: Mapped[str] = mapped_column(String(100), index=True)
    label: Mapped[str] = mapped_column(String(255))
    case_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class CalibrationScoreModel(Base):
    __tablename__ = "calibration_scores"
    __table_args__ = (
        UniqueConstraint("tenant_id", "review_id", name="uq_calibration_scores_tenant_review"),
        ForeignKeyConstraint(
            ["tenant_id", "cohort_id"],
            ["calibration_cohorts.tenant_id", "calibration_cohorts.cohort_id"],
            name="fk_calibration_scores_cohort_tenant",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_calibration_scores_session_tenant",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "review_id"],
            ["submission_reviews.tenant_id", "submission_reviews.id"],
            name="fk_calibration_scores_review_tenant",
        ),
        Index("ix_calibration_scores_tenant_cohort", "tenant_id", "cohort_id"),
        Index("ix_calibration_scores_tenant_session", "tenant_id", "session_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    cohort_id: Mapped[str] = mapped_column(String(100), index=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    review_id: Mapped[str] = mapped_column(String(36), index=True)
    reviewer_id: Mapped[str] = mapped_column(String(100), index=True)
    review_mode: Mapped[str] = mapped_column(String(32), default="assisted_review")
    blindness_receipt: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    composite_score: Mapped[float] = mapped_column(Float)
    dimension_scores: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class CalibrationAdjudicationModel(Base):
    __tablename__ = "calibration_adjudications"
    __table_args__ = (
        UniqueConstraint("tenant_id", "session_id", name="uq_calibration_adjudications_tenant_session"),
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_calibration_adjudications_session_tenant",
        ),
        Index("ix_calibration_adjudications_tenant_session", "tenant_id", "session_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    adjudicator_id: Mapped[str] = mapped_column(String(100), index=True)
    classification: Mapped[str] = mapped_column(String(64))
    dimension_scores: Mapped[list] = mapped_column(JSON)
    adjudicator_note: Mapped[str] = mapped_column(Text)
    blind_review_ids: Mapped[list] = mapped_column(JSON)
    instrument_hash: Mapped[str] = mapped_column(String(64))
    rubric_version: Mapped[str] = mapped_column(String(64))
    model_id: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class AssistantFeedbackModel(Base):
    __tablename__ = "assistant_feedback"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_assistant_feedback_session_tenant",
        ),
        Index("ix_assistant_feedback_tenant_session", "tenant_id", "session_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    candidate_id: Mapped[str] = mapped_column(String(100), index=True)
    helpful: Mapped[bool] = mapped_column(Boolean)
    confusion_tags: Mapped[list] = mapped_column(JSON)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class InterpretationViewModel(Base):
    __tablename__ = "interpretation_views"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_interpretation_views_session_tenant",
        ),
        Index("ix_interpretation_views_tenant_session", "tenant_id", "session_id"),
    )

    view_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    payload: Mapped[dict] = mapped_column(JSON)
    projection_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    stream_position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class FairnessSmokeRunModel(Base):
    __tablename__ = "fairness_smoke_runs"
    __table_args__ = (Index("ix_fairness_smoke_runs_tenant_created", "tenant_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    scope: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), index=True)
    created_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    submitted_job_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_session_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    evidence_refs: Mapped[dict] = mapped_column(JSON, default=dict)
    summary: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


# ---------------------------------------------------------------------------
# Phase 2B.4 — operational vs analytics data split.
#
# These tables hold pseudonymous aggregates for cross-tenant analysis.
# Classified GLOBAL_SHARED and intentionally have no ``tenant_id``: every
# row is keyed on ``cohort_id`` (a stable digest of ``tenant_id || person_id``)
# so no operational identifiers leak into the analytics layer. We use a
# ``analytics_*`` table-name prefix instead of a Postgres-only
# ``analytics`` schema so the SQLite test harness keeps working unchanged.
# ---------------------------------------------------------------------------


class AnalyticsScoreCompletionModel(Base):
    """One row per completed score run; emitted from ``record_score_run``."""

    __tablename__ = "analytics_score_completions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    cohort_id: Mapped[str] = mapped_column(String(64), index=True)
    scorer_version: Mapped[str] = mapped_column(String(64))
    rubric_record_id: Mapped[str] = mapped_column(String(36), index=True)
    rubric_version: Mapped[str] = mapped_column(String(64))
    rubric_owner_kind: Mapped[str] = mapped_column(String(16))  # 'global' | 'tenant'
    overall_score: Mapped[float | None] = mapped_column(nullable=True)
    needs_human_review: Mapped[bool] = mapped_column(Boolean, default=False)
    completed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, default=_utc_now
    )


class AnalyticsSessionSubmissionModel(Base):
    """One row per session that transitions to a terminal state."""

    __tablename__ = "analytics_session_submissions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    cohort_id: Mapped[str] = mapped_column(String(64), index=True)
    case_key: Mapped[str] = mapped_column(String(128), index=True)
    case_version: Mapped[str] = mapped_column(String(64))
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, default=_utc_now
    )


class AnalyticsReviewOverrideModel(Base):
    """One row per human review override; tracks AI/human deltas only."""

    __tablename__ = "analytics_review_overrides"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    cohort_id: Mapped[str] = mapped_column(String(64), index=True)
    override_direction: Mapped[str] = mapped_column(String(16))  # 'up' | 'down' | 'flat'
    dimension_count: Mapped[int] = mapped_column(Integer, default=0)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, default=_utc_now
    )


class AnalyticsAICallSummaryModel(Base):
    """One row per LLM call; tracks model + latency only, never raw text."""

    __tablename__ = "analytics_ai_call_summaries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    cohort_id: Mapped[str] = mapped_column(String(64), index=True)
    agent_type: Mapped[str] = mapped_column(String(32), index=True)
    resolved_model: Mapped[str] = mapped_column(String(128), index=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, default=_utc_now
    )


class AnalyticsDeliveryEventModel(Base):
    """Durable delivery queue for pseudonymous analytics aggregate rows."""

    __tablename__ = "analytics_delivery_events"
    __table_args__ = (
        UniqueConstraint("source_table", "source_id", name="uq_analytics_delivery_source"),
        Index("ix_analytics_delivery_due", "status", "next_attempt_at"),
        Index("ix_analytics_delivery_lock", "status", "locked_until"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    source_table: Mapped[str] = mapped_column(String(128), index=True)
    source_id: Mapped[str] = mapped_column(String(36), index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), index=True, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    lock_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class FeedbackChatMessageModel(Base):
    __tablename__ = "feedback_chat_messages"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "session_id"], ["sessions.tenant_id", "sessions.id"],
                             name="fk_feedback_chat_session_tenant"),
        Index("ix_feedback_chat_tenant_session_created", "tenant_id", "session_id", "created_at"),
        CheckConstraint("role IN ('candidate', 'assistant')", name="ck_feedback_chat_role"),
        CheckConstraint("status IN ('pending', 'delivered', 'failed')", name="ck_feedback_chat_status"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100))
    session_id: Mapped[str] = mapped_column(String(36))
    role: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    llm_call_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(String(16))
