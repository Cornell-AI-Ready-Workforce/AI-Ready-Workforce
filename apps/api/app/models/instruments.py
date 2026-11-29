from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.columns import _utc_now


class BusinessContextPackModel(Base):
    __tablename__ = "business_context_packs"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "id",
            name="uq_business_context_packs_tenant_id_id",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    name: Mapped[str] = mapped_column(String(255))
    role_focus: Mapped[str] = mapped_column(Text)
    role_context: Mapped[dict] = mapped_column(JSON, default=dict)
    job_description: Mapped[str] = mapped_column(Text)
    core_task_description: Mapped[str] = mapped_column(Text, default="")
    materials_hints: Mapped[list] = mapped_column(JSON, default=list)
    examples: Mapped[list] = mapped_column(JSON)
    constraints: Mapped[dict] = mapped_column(JSON)
    field_provenance: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class GeneratorConversationModel(Base):
    __tablename__ = "generator_conversations"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "id",
            name="uq_generator_conversations_tenant_id_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "business_context_pack_id"],
            [
                "business_context_packs.tenant_id",
                "business_context_packs.id",
            ],
            name="fk_generator_conversations_tenant_pack",
            ondelete="RESTRICT",
        ),
        Index(
            "ix_generator_conversations_tenant_business_context_pack",
            "tenant_id",
            "business_context_pack_id",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    created_by: Mapped[str] = mapped_column(String(100))
    business_context_pack_id: Mapped[str | None] = mapped_column(
        String(36),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(32), default="collecting")
    turns: Mapped[list] = mapped_column(JSON, default=list)
    slots: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
    )


class GeneratorIdempotencyLedgerModel(Base):
    __tablename__ = "generator_idempotency_ledger"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "id",
            name="uq_generator_idempotency_ledger_tenant_id_id",
        ),
        UniqueConstraint(
            "tenant_id",
            "operation",
            "key",
            name="uq_generator_idempotency_operation_key",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    operation: Mapped[str] = mapped_column(String(64))
    key: Mapped[str] = mapped_column(String(255))
    fingerprint: Mapped[str] = mapped_column(String(64))
    job_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    result_ref: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
    )


class SourcePackModel(Base):
    __tablename__ = "source_packs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_source_packs_tenant_id_id"),
        Index("ix_source_packs_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text)
    source_type: Mapped[str] = mapped_column(String(64), index=True)
    materials: Mapped[list] = mapped_column(JSON)
    permissions: Mapped[dict] = mapped_column(JSON)
    retention_ttl_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reviewer_note_visibility: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32), index=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CaseSpecModel(Base):
    __tablename__ = "case_specs"
    __table_args__ = (
        # Phase 2A.8: composite UNIQUE so child tables (task_families,
        # case_datasets) can declare composite tenant-aware FKs.
        UniqueConstraint("tenant_id", "id", name="uq_case_specs_tenant_id_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    context_pack_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    source_pack_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(255))
    scenario: Mapped[str] = mapped_column(Text)
    artifacts: Mapped[list] = mapped_column(JSON)
    metrics: Mapped[list] = mapped_column(JSON)
    allowed_tools: Mapped[list] = mapped_column(JSON)
    simulator_template_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    simulator_block_ids: Mapped[list] = mapped_column(JSON)
    simulator_tool_ids: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(32))
    version: Mapped[str] = mapped_column(String(32))
    assessment_format: Mapped[str] = mapped_column(String(64), default="analysis_simulation")
    datasets: Mapped[list] = mapped_column(JSON)
    parts: Mapped[list] = mapped_column(JSON)
    blueprint_summary: Mapped[dict] = mapped_column(JSON)
    blueprint_validation: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TaskFamilyModel(Base):
    __tablename__ = "task_families"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_task_families_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "case_id"],
            ["case_specs.tenant_id", "case_specs.id"],
            name="fk_task_families_case_tenant",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    case_id: Mapped[str] = mapped_column(String(36), index=True)
    variants: Mapped[list] = mapped_column(JSON)
    rubric_id: Mapped[str] = mapped_column(String(36), index=True)
    status: Mapped[str] = mapped_column(String(32))
    template_lifecycle_status: Mapped[str] = mapped_column(String(32), default="draft")
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    activated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, server_default=text("now()"))
    generation_diagnostics: Mapped[dict] = mapped_column(JSON)
    scoring_config: Mapped[dict] = mapped_column(JSON)
    validity_review: Mapped[dict | None] = mapped_column(JSON, nullable=False)
    governance_policy: Mapped[dict] = mapped_column(JSON, default=dict)
    flow_config: Mapped[dict] = mapped_column(JSON, default=dict)
    data_pack_contract_version: Mapped[str] = mapped_column(String(32), default="1.0")


class RubricModel(Base):
    __tablename__ = "rubrics"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner_tenant_id: Mapped[str | None] = mapped_column(String(100), index=True, nullable=True)
    dimensions: Mapped[list] = mapped_column(JSON)
    failure_modes: Mapped[list] = mapped_column(JSON)
    version: Mapped[str] = mapped_column(String(32))


class TaskQualitySignalModel(Base):
    __tablename__ = "task_quality_signals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "task_family_id"],
            ["task_families.tenant_id", "task_families.id"],
            name="fk_task_quality_signals_task_family_tenant",
        ),
        Index("ix_task_quality_signals_tenant_task_family", "tenant_id", "task_family_id"),
    )

    task_family_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    variant_count: Mapped[int] = mapped_column(Integer)
    diversity_score: Mapped[float] = mapped_column(Float)
    clarity_score: Mapped[float] = mapped_column(Float)
    realism_score: Mapped[float] = mapped_column(Float)
    variant_stability_score: Mapped[float] = mapped_column(Float)
    admin_acceptance_rate: Mapped[float] = mapped_column(Float)
    mean_edit_distance: Mapped[float] = mapped_column(Float)
    rubric_leakage_detected: Mapped[bool] = mapped_column(Boolean)
    diversity_fail_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)
    leakage_rule_hits: Mapped[list] = mapped_column(JSON)
    grounding_coverage_score: Mapped[float] = mapped_column(Float)
    quality_score: Mapped[float] = mapped_column(Float)
    evaluated_by_role: Mapped[str | None] = mapped_column(String(64), nullable=True)
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class CaseDatasetModel(Base):
    __tablename__ = "case_datasets"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "case_id"],
            ["case_specs.tenant_id", "case_specs.id"],
            name="fk_case_datasets_case_tenant",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    case_id: Mapped[str] = mapped_column(String(36), index=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text)
    row_count: Mapped[int] = mapped_column(Integer)
    file_path: Mapped[str] = mapped_column(String(512))
    schema_json: Mapped[dict] = mapped_column(JSON)
    precomputed_queries: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
