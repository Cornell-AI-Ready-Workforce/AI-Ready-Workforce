from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.columns import _utc_now


class LLMCallRecordModel(Base):
    __tablename__ = "llm_call_records"
    __table_args__ = (
        Index("ix_llm_call_records_tenant_created_at", "tenant_id", "created_at"),
        Index("ix_llm_call_records_session_turn", "session_id", "assistant_turn_id"),
        Index("ix_llm_call_records_tenant_session_agent", "tenant_id", "session_id", "agent_type"),
        Index("ix_llm_call_records_tenant_job", "tenant_id", "job_id"),
        Index("ix_llm_call_records_tenant_case", "tenant_id", "case_id"),
        Index(
            "ix_llm_call_records_replay_key",
            "tenant_id",
            "score_run_id",
            "request_fingerprint",
        ),
        UniqueConstraint(
            "tenant_id",
            "score_run_id",
            "call_ordinal",
            name="uq_llm_call_records_run_ordinal",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "score_run_id"],
            ["score_runs.tenant_id", "score_runs.id"],
            name="fk_llm_call_records_score_run_tenant",
        ),
        CheckConstraint(
            "cost_usd >= 0",
            name="ck_llm_call_records_cost_usd_nonnegative",
        ),
        CheckConstraint(
            "cost_source IN ('provider_reported', 'litellm_calculated', 'unpriced')",
            name="ck_llm_call_records_cost_source",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    agent_type: Mapped[str] = mapped_column(String(32), index=True)
    provider: Mapped[str] = mapped_column(String(64), default="litellm")
    model_id_called: Mapped[str] = mapped_column(String(128))
    model_id_served: Mapped[str] = mapped_column(String(128))
    purpose: Mapped[str] = mapped_column(String(128))
    session_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    job_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    case_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    case_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    rubric_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    scorer_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    prompt_pack_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    request_params: Mapped[dict] = mapped_column(JSON, default=dict)
    score_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    dimension: Mapped[str | None] = mapped_column(String(128), nullable=True)
    assistant_turn_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    request_message_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    step_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tool_invocation_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    call_ordinal: Mapped[int | None] = mapped_column(Integer, nullable=True)
    raw_response_body: Mapped[str] = mapped_column(Text)
    finish_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer)
    first_chunk_ms: Mapped[int | None] = mapped_column(Integer, nullable=True, info={"export": False})
    first_output_ms: Mapped[int | None] = mapped_column(Integer, nullable=True, info={"export": False})
    cached_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True, info={"export": False})
    reasoning_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True, info={"export": False})
    stage: Mapped[str | None] = mapped_column(String(32), nullable=True, info={"export": False})
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(20, 10), nullable=True)
    cost_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    priced_model_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    pricing_catalog_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    gateway_call_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    upstream_response_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    gateway_duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    gateway_overhead_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    gateway_attempted_retries: Mapped[int | None] = mapped_column(Integer, nullable=True)
    gateway_attempted_fallbacks: Mapped[int | None] = mapped_column(Integer, nullable=True)
    upstream_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    hedge_role: Mapped[str | None] = mapped_column(String(16), nullable=True)
    winner: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # L530: the latest thought-summary heading of a workspace-turn call. Model text, purged with the raw body.
    thought_heading: Mapped[str | None] = mapped_column(String(160), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    # WS10 A2 append-only retention: set when the replay body is purged, so a
    # replay read can distinguish a cleared body (explicit cache-miss) from one
    # that was never recorded. NULL means the body is present or never existed.
    raw_body_purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class LLMAccountingRejectionModel(Base):
    """Global countable ledger for calls rejected before tenant attribution."""

    __tablename__ = "llm_accounting_rejections"
    __table_args__ = (
        CheckConstraint(
            "reason = 'missing_context'",
            name="ck_llm_accounting_rejections_reason",
        ),
        Index(
            "ix_llm_accounting_rejections_reason_created",
            "reason",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    agent_type: Mapped[str] = mapped_column(String(32))
    provider: Mapped[str] = mapped_column(String(64))
    model_id_called: Mapped[str] = mapped_column(String(128))
    model_id_served: Mapped[str] = mapped_column(String(128))
    reason: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
