"""Score-run lineage and durable per-dimension judge provenance."""

from datetime import datetime
from sqlalchemy import Boolean, DateTime, ForeignKeyConstraint, Index, Integer, JSON, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base
from app.models.columns import _utc_now


class ScoreRunModel(Base):
    """Score-attempt record.

    Store one row per scoring attempt. At most one run is current per tenant
    and session. When a rescore succeeds, the service marks the new row
    current and clears the prior current flag in one transaction.

    Records the exact rubric row directly (record id, version, and owner) so
    rubric provenance is auditable without re-resolving authoring data.
    """

    __tablename__ = "score_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_score_runs_session_tenant",
        ),
        Index("ix_score_runs_tenant_session", "tenant_id", "session_id"),
        # WS10 A3: tenant-scoped uniqueness of the run id so ``score_results``
        # can carry a composite ``(tenant_id, score_run_id)`` FK back to its run.
        UniqueConstraint("tenant_id", "id", name="uq_score_runs_tenant_id"),
        # At most one current run per session (partial unique index). The
        # sqlite predicate stays until the isolated-tier SQLite purge: those
        # databases are built via create_all, and a UNIQUE index without the
        # predicate would reject historical non-current runs (breaks rescore).
        Index(
            "uq_score_runs_current_per_session",
            "tenant_id",
            "session_id",
            unique=True,
            sqlite_where=text("is_current = 1"),
            postgresql_where=text("is_current = true"),
        ),
        # WS10 A3: one run per (job, attempt) so a lease reclaim after a crash
        # cannot insert a duplicate run for the same score-job attempt.
        UniqueConstraint("tenant_id", "job_id", "job_attempt", name="uq_score_runs_job_attempt"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    scorer_version: Mapped[str] = mapped_column(String(32))
    rubric_record_id: Mapped[str] = mapped_column(String(36))
    rubric_version: Mapped[str] = mapped_column(String(32))
    rubric_owner_tenant_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    assessment_template_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="completed")
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    # WS10 A3: input-boundary position captured when the attempt starts, plus
    # the served-model id and scoring mode.
    input_stream_position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_id_served: Mapped[str | None] = mapped_column(String(128), nullable=True)
    mode: Mapped[str | None] = mapped_column(String(16), nullable=True, default="live")
    reviewer_key_present: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )
    # WS10 A3: the score job + attempt that produced this run (crash-safety).
    job_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    job_attempt: Mapped[int | None] = mapped_column(Integer, nullable=True)
    judge_checkpoint_provenance: Mapped[dict | None] = mapped_column(JSON, nullable=True, info={"export": False})
