"""Score and report rows, including app-populated JSON projections."""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKeyConstraint, Integer, JSON, String, event
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.columns import _utc_now


class ScoreResultModel(Base):
    __tablename__ = "score_results"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_score_results_session_tenant",
        ),
        # WS10 A3: score results are append-only across runs. A session can
        # carry more than one result row (one per score attempt); the serving
        # row is the one whose ``score_run`` is ``is_current=True``. The
        # per-session uniqueness that enforced overwrite semantics is dropped,
        # and each result points at its owning run via a composite tenant-scoped
        # FK (extends ADR 0006 / ADR 0012 D25).
        ForeignKeyConstraint(
            ["tenant_id", "score_run_id"],
            ["score_runs.tenant_id", "score_runs.id"],
            name="fk_score_results_score_run_tenant",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    # WS10 A3: every result belongs to a run. NOT NULL — there is no bare,
    # runless result; the serving read requires a completed+current run.
    score_run_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    objective_metrics: Mapped[dict] = mapped_column(JSON)
    overall_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    dimension_scores: Mapped[dict] = mapped_column(JSON)
    adaptive_feedback_pair: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # The stored-row default of the rows written before this column; a later schema change drops it.
    scoring_protocol: Mapped[str] = mapped_column(String(16), default="legacy", server_default="legacy")
    session_record: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    guidance_uptake: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    classified_turns_reused: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    confidence: Mapped[float] = mapped_column(Float)
    needs_human_review: Mapped[bool] = mapped_column(Boolean)
    scorer_version: Mapped[str] = mapped_column(String(32))
    rubric_version: Mapped[str] = mapped_column(String(32))
    task_family_version: Mapped[str] = mapped_column(String(32))
    model_id: Mapped[str] = mapped_column(String(128))
    llm_traces: Mapped[list] = mapped_column(JSON)
    evaluator_conformance: Mapped[dict] = mapped_column(JSON, default=dict)
    dimension_evidence: Mapped[dict] = mapped_column(JSON)
    trigger_codes: Mapped[list] = mapped_column(JSON)
    trigger_evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    trigger_impacts: Mapped[list] = mapped_column(JSON)
    scored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    tool_version_at_decision: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notice_delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ReportModel(Base):
    __tablename__ = "reports"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_reports_session_tenant",
        ),
    )

    session_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    score_result_id: Mapped[str] = mapped_column(String(36), nullable=False, info={"export": False})
    payload: Mapped[dict] = mapped_column(JSON)
    projection_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    stream_position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


@event.listens_for(ReportModel, "before_insert")
@event.listens_for(ReportModel, "before_update")
def _report_result_id(mapper, connection, row):
    embedded = row.payload.get("score_result") if isinstance(row.payload, dict) else None
    result_id = embedded.get("id") if isinstance(embedded, dict) else None
    if not isinstance(result_id, str) or not result_id:
        raise ValueError("report_score_result_id_required: persist a serialized Report containing score_result.id")
    row.score_result_id = result_id
