from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    Field,
)
from app.schemas.common import MetricSpec, organization_id_field


class DatasetColumn(BaseModel):
    name: str
    dtype: str
    description: str = ""
    sample_values: list[str] = Field(default_factory=list)


class DatasetSchema(BaseModel):
    columns: list[DatasetColumn] = Field(default_factory=list)


class PrecomputedQuery(BaseModel):
    pattern: str
    normalized: str
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)


class CaseDataset(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    case_id: UUID | None = None
    name: str
    description: str = ""
    row_count: int = 0
    file_path: str = ""
    dataset_schema: DatasetSchema = Field(default_factory=DatasetSchema)
    precomputed_queries: list[PrecomputedQuery] = Field(default_factory=list)


class CasePart(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    title: str
    description: str = ""
    part_type: str = "exploration"
    time_limit_minutes: int | None = None
    deliverable_type: str | None = None


AssessmentFormat = Literal["analysis_simulation", "case_study", "sql_proficiency", "facilitator_feedback"]


class CaseBlueprintSummary(BaseModel):
    workspace_modes: list[str] = Field(default_factory=list)
    deliverable_types: list[str] = Field(default_factory=list)
    rubric_dimension_keys: list[str] = Field(default_factory=list)
    dataset_names: list[str] = Field(default_factory=list)
    part_titles: list[str] = Field(default_factory=list)


BlueprintValidationStatus = Literal["draft", "validated"]


class CaseBlueprintValidation(BaseModel):
    status: BlueprintValidationStatus = "draft"
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    validated_at: datetime | None = None


class CaseCreate(BaseModel):
    context_pack_id: UUID | None = None
    source_pack_id: UUID | None = None
    title: str
    scenario: str
    artifacts: list[dict[str, Any]] = Field(default_factory=list)
    metrics: list[MetricSpec] = Field(default_factory=list)
    allowed_tools: list[str] = Field(default_factory=list)
    simulator_template_id: str | None = None
    simulator_block_ids: list[str] = Field(default_factory=list)
    simulator_tool_ids: list[str] = Field(default_factory=list)
    assessment_format: AssessmentFormat = "analysis_simulation"


class CaseUpdate(BaseModel):
    source_pack_id: UUID | None = None
    title: str | None = None
    scenario: str | None = None
    artifacts: list[dict[str, Any]] | None = None
    metrics: list[MetricSpec] | None = None
    allowed_tools: list[str] | None = None
    simulator_template_id: str | None = None
    simulator_block_ids: list[str] | None = None
    simulator_tool_ids: list[str] | None = None
    assessment_format: AssessmentFormat | None = None
    status: str | None = None


GenerateMode = Literal["live", "fixture"]


class CaseGenerateRequest(BaseModel):
    mode: GenerateMode = "live"
    template_id: str | None = None
    variant_count: int | None = Field(default=None, ge=5, le=20)
    model_override: str | None = None
    reasoning_effort: str | None = None
    thinking_budget_tokens: int | None = None


class CaseSpec(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    tenant_id: str = organization_id_field()
    context_pack_id: UUID | None = None
    source_pack_id: UUID | None = None
    title: str
    scenario: str
    artifacts: list[dict[str, Any]] = Field(default_factory=list)
    metrics: list[MetricSpec] = Field(default_factory=list)
    allowed_tools: list[str] = Field(default_factory=list)
    simulator_template_id: str | None = None
    simulator_block_ids: list[str] = Field(default_factory=list)
    simulator_tool_ids: list[str] = Field(default_factory=list)
    status: str = "draft"
    version: str = "0.1.0"
    assessment_format: AssessmentFormat = "analysis_simulation"
    datasets: list[CaseDataset] = Field(default_factory=list)
    parts: list[CasePart] = Field(default_factory=list)
    blueprint_summary: CaseBlueprintSummary = Field(default_factory=CaseBlueprintSummary)
    blueprint_validation: CaseBlueprintValidation = Field(default_factory=CaseBlueprintValidation)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class TaskVariant(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    prompt: str
    skill: str | None = None
    difficulty_level: str | None = None
    round_hint: str | None = None
    estimated_minutes: int | None = None
    deliverables: list[str] = Field(default_factory=list)
    artifact_refs: list[str] = Field(default_factory=list)


RubricScoreRole = Literal["primary", "evidence_facet", "metadata"]


class RubricDimension(BaseModel):
    key: str
    anchor: str
    weight: float = 1.0
    score_role: RubricScoreRole = "primary"
    evaluation_points: list[str] = Field(default_factory=list)
    evidence_signals: list[str] = Field(default_factory=list)
    common_failure_modes: list[str] = Field(default_factory=list)
    score_bands: dict[str, str] = Field(default_factory=dict)


class Rubric(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    dimensions: list[RubricDimension]
    failure_modes: list[str] = Field(default_factory=list)
    version: str = "0.1.0"
