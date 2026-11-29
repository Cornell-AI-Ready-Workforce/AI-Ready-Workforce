from __future__ import annotations

from typing import Any, Literal

from pydantic import (
    BaseModel,
    Field,
)
from app.schemas.cases import RubricDimension
from app.schemas.common import organization_id_field


SixPEvidenceDimensionKey = Literal[
    "problem_framing",
    "planning_decomposition",
    "prompting_ai_collaboration",
    "production_quality",
    "proof_verification",
    "professional_judgment",
]


TemplateSlotType = Literal["text", "number", "choice", "artifact", "widget", "rubric"]


WidgetKind = Literal[
    "brief",
    "document",
    "table",
    "chart",
    "query",
    "html",
    "assistant",
    "notes",
    "editor",
    "submission",
    "reflection",
]


ExternalAIPolicy = Literal["prohibited", "allowed", "required"]


AssessmentCaseStatus = Literal["draft", "harness_failed", "harness_passed", "published", "archived"]


HarnessCheckStatus = Literal["passed", "failed"]


HarnessResultStatus = Literal["passed", "failed"]


class RoleWorkModel(BaseModel):
    id: str
    role_name: str
    seniority_level: str
    common_tasks: list[str] = Field(default_factory=list)
    real_tools: list[str] = Field(default_factory=list)
    work_artifacts: list[str] = Field(default_factory=list)
    stakeholder_interactions: list[str] = Field(default_factory=list)
    decision_points: list[str] = Field(default_factory=list)
    failure_modes: list[str] = Field(default_factory=list)
    employer_expectations: list[str] = Field(default_factory=list)
    ai_use_patterns: list[str] = Field(default_factory=list)
    soft_skill_signals: list[str] = Field(default_factory=list)


class TemplateSlot(BaseModel):
    key: str
    label: str
    slot_type: TemplateSlotType = "text"
    required: bool = True
    description: str = ""
    allowed_values: list[str] = Field(default_factory=list)


class SourceArtifactRequirement(BaseModel):
    key: str
    label: str
    artifact_type: str
    required: bool = True
    description: str = ""


class SourceArtifactSpec(BaseModel):
    id: str
    title: str
    artifact_type: str
    description: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


class EvidenceTaxonomyDimension(BaseModel):
    key: SixPEvidenceDimensionKey
    label: str
    description: str
    evidence_examples: list[str] = Field(default_factory=list)


class EvidenceCoverageItem(BaseModel):
    dimension_key: SixPEvidenceDimensionKey
    event_types: list[str] = Field(default_factory=list)
    output_refs: list[str] = Field(default_factory=list)
    rubric_dimension_keys: list[str] = Field(default_factory=list)


class WidgetSpec(BaseModel):
    id: str
    label: str
    widget_kind: WidgetKind
    description: str = ""
    captures_events: list[str] = Field(default_factory=list)
    required_for_publish: bool = False
    postmessage_schema_version: str | None = None


class EvidenceEvent(BaseModel):
    event_type: str
    description: str
    payload_schema: dict[str, Any] = Field(default_factory=dict)
    rubric_dimension_keys: list[str] = Field(default_factory=list)
    evidence_taxonomy_dimension_keys: list[SixPEvidenceDimensionKey] = Field(default_factory=list)


class AssessmentTemplate(BaseModel):
    id: str
    role_work_model_id: str
    role_name: str
    seniority_level: str
    title: str
    description: str = ""
    runtime_template_id: str | None = None
    scenario_slots: list[TemplateSlot] = Field(default_factory=list)
    artifact_requirements: list[SourceArtifactRequirement] = Field(default_factory=list)
    task_steps: list[str] = Field(default_factory=list)
    allowed_widget_ids: list[str] = Field(default_factory=list)
    allowed_tool_ids: list[str] = Field(default_factory=list)
    timebox_minutes: int = Field(default=60, ge=1)
    expected_evidence: list[EvidenceEvent] = Field(default_factory=list)
    evidence_taxonomy: list[EvidenceTaxonomyDimension] = Field(default_factory=list)
    evidence_coverage: list[EvidenceCoverageItem] = Field(default_factory=list)
    rubric_dimensions: list[RubricDimension] = Field(default_factory=list)
    ai_use_rubric_dimensions: list[RubricDimension] = Field(default_factory=list)
    soft_skill_rubric_dimensions: list[RubricDimension] = Field(default_factory=list)
    scoring_harness_id: str
    feedback_schema: dict[str, Any] = Field(default_factory=dict)
    requires_hidden_ground_truth: bool = True
    external_ai_policy: ExternalAIPolicy = "prohibited"


class AssessmentCase(BaseModel):
    id: str
    tenant_id: str = organization_id_field()
    template_id: str
    role_work_model_id: str
    title: str
    scenario: str
    controlled_slots: dict[str, Any] = Field(default_factory=dict)
    source_artifacts: list[SourceArtifactSpec] = Field(default_factory=list)
    widget_ids: list[str] = Field(default_factory=list)
    allowed_tool_ids: list[str] = Field(default_factory=list)
    expected_evidence: list[str] = Field(default_factory=list)
    rubric_dimension_keys: list[str] = Field(default_factory=list)
    ai_use_rubric_dimension_keys: list[str] = Field(default_factory=list)
    soft_skill_dimension_keys: list[str] = Field(default_factory=list)
    evidence_taxonomy_dimension_keys: list[SixPEvidenceDimensionKey] = Field(default_factory=list)
    hidden_ground_truth: dict[str, Any] = Field(default_factory=dict)
    strong_response_example: str | None = None
    weak_response_example: str | None = None
    difficulty_level: str | None = None
    event_capture_enabled: bool = False
    reviewer_calibration_examples: list[str] = Field(default_factory=list)
    prohibited_content_flags: list[str] = Field(default_factory=list)
    status: AssessmentCaseStatus = "draft"


class HarnessCheck(BaseModel):
    key: str
    label: str
    description: str = ""
    required: bool = True
    action: str


class AssessmentHarness(BaseModel):
    id: str
    template_id: str
    checks: list[HarnessCheck] = Field(default_factory=list)


class HarnessCheckResult(BaseModel):
    key: str
    label: str
    status: HarnessCheckStatus
    message: str
    action: str
    required: bool = True


class AssessmentHarnessResult(BaseModel):
    template_id: str
    case_id: str
    status: HarnessResultStatus
    checks: list[HarnessCheckResult] = Field(default_factory=list)
    required_check_count: int
    passed_check_count: int
    failed_check_count: int


class AssessmentTemplateCatalog(BaseModel):
    role_work_models: list[RoleWorkModel] = Field(default_factory=list)
    templates: list[AssessmentTemplate] = Field(default_factory=list)
    widgets: list[WidgetSpec] = Field(default_factory=list)


class ReviewForm(BaseModel):
    template_id: str
    rubric_dimension_prompts: dict[str, str] = Field(default_factory=dict)
    anchor_links: list[str] = Field(default_factory=list)
    calibration_questions_used: list[str] = Field(default_factory=list)


class AssessmentTemplateDetail(BaseModel):
    role_work_model: RoleWorkModel
    template: AssessmentTemplate
    harness: AssessmentHarness
    seed_case: AssessmentCase
    review_form: ReviewForm | None = None
