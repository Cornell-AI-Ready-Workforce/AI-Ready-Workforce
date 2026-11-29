from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from pydantic import (
    AliasChoices,
    BaseModel,
    Field,
    field_validator,
    model_validator,
)
from app.content.cowork_look import legacy_accent_look
from app.schemas.cases import Rubric, TaskVariant
from app.schemas.document_look import DocumentLook, LookValidationError
from app.schemas.score_protocols import UNSET_SCORING_PROTOCOL, ScoringBinding
from app.schemas.scoring_units import ScoringUnit
from app.schemas.source_packs import SourcePackMaterial


AssessmentTemplateLifecycleStatus = Literal[
    "draft",
    "hr_validity_review",
    "approved",
    "published",
    "active",
    "under_review",
    "deprecated",
    "archived",
]


TaskFamilyAttemptMode = Literal["single_attempt", "two_attempt"]


TaskFamilyRubricBehavior = Literal["baseline", "swapped"]


class TaskFamilyAttemptConfig(BaseModel):
    key: str
    company: str | None = Field(default=None, exclude_if=lambda value: value is None)
    task_variant_id: UUID | None = None
    pack_variant: str
    source_pack_id: UUID | None = None
    rubric_behavior: TaskFamilyRubricBehavior
    rubric_id: UUID | None = None
    assessment_template_id: str | None = None


# Family creation records this value when the request names none (H34); a stored family keeps its value.
NEW_FAMILY_MATERIAL_FORMATS = "html_v1"


class TaskFamilyFlowConfig(BaseModel):
    assistant_persona: Literal["generic_v3"] | None = Field(default=None, exclude_if=lambda value: value is None)
    scoring_protocol: str = Field(default=UNSET_SCORING_PROTOCOL, exclude_if=lambda value: value == UNSET_SCORING_PROTOCOL)
    scoring_binding: ScoringBinding | None = Field(default=None, exclude_if=lambda value: value is None)
    # Slot key to role (L547): "primary" is the task's main deliverable; other roles are any id. Slots of
    # different tasks that are the same deliverable share a role, and so one feedback label.
    deliverable_roles: dict[str, str] | None = Field(default=None, exclude_if=lambda value: value is None)
    deliverable_labels: dict[str, str] | None = Field(default=None, exclude_if=lambda value: value is None)
    primary_source_label: str | None = Field(default=None, exclude_if=lambda value: value is None)
    look: DocumentLook | None = Field(default=None, exclude_if=lambda value: value is None)
    # How curation, activation and the generator store materials (H34, instruments-and-evidence.md
    # § Material formats): html_v1 converts them to the HTML formats, as_authored keeps them.
    # Families created before H34 have none and keep their materials as authored.
    material_formats: Literal["html_v1", "as_authored"] | None = Field(
        default=None, exclude_if=lambda value: value is None)
    coaching_topics: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)
    coaching_sources: dict[str, str] = Field(default_factory=dict, exclude_if=lambda value: not value)
    coaching_checks: dict[str, Annotated[int, Field(strict=True, ge=1)]] = Field(default_factory=dict, exclude_if=lambda value: not value)
    attempt_mode: TaskFamilyAttemptMode = "single_attempt"
    allow_single_attempt: bool = True
    attempts: list[TaskFamilyAttemptConfig] = Field(
        default_factory=lambda: [
            TaskFamilyAttemptConfig(
                key="attempt_1",
                pack_variant="baseline",
                rubric_behavior="baseline",
            )
        ]
    )

    @model_validator(mode="before")
    @classmethod
    def resolve_stored_document_accent(cls, value: Any) -> Any:
        if isinstance(value, dict) and "document_accent" in value:
            flow = dict(value)
            accent = flow.pop("document_accent")
            if flow.get("look") is not None:
                raise LookValidationError("look_value:document_accent")
            flow["look"] = legacy_accent_look(accent)
            return flow
        return value

    @model_validator(mode="after")
    def validate_deliverable_roles(self) -> TaskFamilyFlowConfig:
        roles = self.deliverable_roles
        if roles is None:
            return self
        # "primary_source" would give the label key primary_source_label, which names the request source.
        problems = [
            *("slot_blank" for slot in roles if not slot.strip()),
            *(f"role_id:{slot}:{role} (a role id matches ^[a-z][a-z0-9_]*$)" for slot, role in roles.items()
              if re.fullmatch(r"[a-z][a-z0-9_]*", role) is None),
            *(f"primary_source:{slot}" for slot, role in roles.items() if role == "primary_source"),
            *(["primary_missing"] if "primary" not in roles.values() else []),
        ]
        if problems:
            raise ValueError(f"flow_config_deliverable_roles_invalid:{problems[0]}")
        return self

    @model_validator(mode="after")
    def validate_scoring_binding(self) -> TaskFamilyFlowConfig:
        # A draft may hold steps_v1 before its binding ships; publication and activation refuse
        # a steps_v1 flow config with no binding (data_pack_validation.require_live_scoring).
        if self.scoring_protocol != "steps_v1" and self.scoring_binding is not None:
            raise ValueError("flow_config_scoring_binding_unexpected")
        return self

    @model_validator(mode="after")
    def validate_assistant_company(self) -> TaskFamilyFlowConfig:
        if self.assistant_persona == "generic_v3":
            for attempt in self.attempts:
                if not attempt.company or not attempt.company.strip():
                    raise ValueError(f"generic_v3_company_required:{attempt.key}")
        return self

    @model_validator(mode="after")
    def validate_coaching_maps(self) -> TaskFamilyFlowConfig:
        for topic, path in self.coaching_sources.items():
            if topic not in self.coaching_topics:
                raise ValueError(f"coaching_source_topic_not_in_coaching_topics: {topic}")
            if not path.strip():
                raise ValueError(f"coaching_source_path_empty: {topic}")
        for topic in self.coaching_checks:
            if topic not in self.coaching_topics:
                raise ValueError(f"coaching_check_topic_not_in_coaching_topics: {topic}")
        return self

    @model_validator(mode="after")
    def validate_attempt_protocol(self) -> TaskFamilyFlowConfig:
        expected_keys = (
            ["attempt_1"]
            if self.attempt_mode == "single_attempt"
            else ["attempt_1", "attempt_2"]
        )
        if [attempt.key for attempt in self.attempts] != expected_keys:
            raise ValueError(
                "flow_config attempts must be ordered as " + ", ".join(expected_keys)
            )
        pack_variants = [attempt.pack_variant.strip() for attempt in self.attempts]
        if any(not value for value in pack_variants):
            raise ValueError("flow_config pack_variant must be non-empty")
        if len(set(pack_variants)) != len(pack_variants):
            raise ValueError("flow_config pack_variant values must be unique")
        return self


# A flow config that a request, a manifest, the case generator or a new TaskFamily creates scores with steps_v1.
# A stored family or snapshot without the key reads as unset, so the TaskFamilyFlowConfig default
# stays unset and its type stays str for reads; any value other than steps_v1 is retired.
NEW_FLOW_SCORING_PROTOCOL: Literal["steps_v1"] = "steps_v1"


class NewTaskFamilyFlowConfig(TaskFamilyFlowConfig):
    """The flow config of a request or a manifest. It accepts steps_v1 only, its default (L539, L541)."""

    scoring_protocol: Literal["steps_v1"] = NEW_FLOW_SCORING_PROTOCOL
    allow_single_attempt: bool = False

    @model_validator(mode="before")
    @classmethod
    def refuse_document_accent(cls, value: Any) -> Any:
        if isinstance(value, dict) and "document_accent" in value:
            raise LookValidationError("look_value:document_accent:use flow_config.look")
        return value


class DataPackValidationAttemptReport(BaseModel):
    key: str
    pack_variant: str
    task_variant_id: UUID
    source_pack_id: UUID | None = None
    rubric_id: UUID


class DataPackValidationReport(BaseModel):
    valid: bool
    contract_version: str
    attempts: list[DataPackValidationAttemptReport] = Field(default_factory=list)
    error: str | None = None


class TaskFamily(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    case_id: UUID
    variants: list[TaskVariant] = Field(default_factory=list)
    rubric_id: UUID
    rubric: Rubric | None = None
    status: str = "generated"
    template_lifecycle_status: AssessmentTemplateLifecycleStatus = "draft"
    version: int = Field(default=1, ge=1)
    activated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    generation_diagnostics: dict[str, Any] = Field(default_factory=dict)
    validity_review: dict[str, Any] | None = None
    governance_policy: dict[str, Any] = Field(default_factory=dict)
    flow_config: TaskFamilyFlowConfig = Field(
        default_factory=lambda: TaskFamilyFlowConfig(scoring_protocol=NEW_FLOW_SCORING_PROTOCOL))
    data_pack_contract_version: str = "1.0"
    # The scenario's scoring unit (L537), read from the task_families.scoring_config column, where {} means none.
    # model_dump leaves it out, so API responses never carry it; a dump and validate round trip drops it too.
    scoring_unit: ScoringUnit | None = Field(
        default=None, exclude=True, validation_alias=AliasChoices("scoring_unit", "scoring_config"))

    @field_validator("scoring_unit", mode="before")
    @classmethod
    def _stored_without_unit(cls, value: Any) -> Any:
        return None if value == {} else value


def task_family_row(family: TaskFamily) -> dict[str, Any]:
    """The task_families row payload: the family and its scoring unit, or {} when it has none."""
    unit = family.scoring_unit
    return {**family.model_dump(mode="json"), "scoring_config": unit.model_dump(mode="json") if unit else {}}


class ModelInvocationTrace(BaseModel):
    call_count: int = Field(default=1, ge=1, exclude_if=lambda value: value == 1)
    failure_code: str | None = Field(default=None, exclude_if=lambda value: value is None)
    purpose: str | None = Field(default=None, exclude_if=lambda value: value is None)
    provider: str
    model: str
    latency_ms: int
    model_served: str | None = Field(default=None, exclude_if=lambda value: value is None)
    gateway_call_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    gateway_duration_ms: int | None = Field(default=None, exclude_if=lambda value: value is None)
    gateway_attempted_retries: int | None = Field(default=None, exclude_if=lambda value: value is None)
    gateway_attempted_fallbacks: int | None = Field(default=None, exclude_if=lambda value: value is None)
    check_verdicts: list[dict[str, Any]] = Field(default_factory=list, exclude_if=lambda value: not value)


class GenerationResult(BaseModel):
    task_family: TaskFamily
    rubric: Rubric
    model_trace: ModelInvocationTrace | None = None
    # Worker-internal carrier. Excluding it from job-result serialization keeps
    # reviewer-only grounding out of the candidate-readable job endpoint.
    synthesized_materials: list[SourcePackMaterial] = Field(default_factory=list, exclude=True)


class AssessmentValidityReview(BaseModel):
    approved: bool = False
    job_task_grounding: str | None = None
    competency_map: list[str] = Field(default_factory=list)
    role_level: str | None = None
    hr_reviewability: str | None = None
    accommodation_policy: str | None = None
    ai_use_policy: str | None = None
    scoring_boundaries: str | None = None
    reviewer: str | None = None
    approval_rationale: str | None = None


class AssessmentGovernancePolicy(BaseModel):
    ai_mode: Literal["disabled", "allowed", "required", "mixed"] = "allowed"
    duration_minutes: int | None = Field(default=None, ge=1)
    modality: Literal["written", "data", "presentation", "oral", "multi_step"] = "written"
    human_review_threshold: float | None = Field(default=None, ge=0, le=1)
    candidate_feedback_visibility: Literal["none", "summary", "full"] = "summary"
    integrity_ai_accommodation_policy: str | None = None
    retention_audit_policy: str | None = None


class TaskFamilyPublishRequest(BaseModel):
    approver_note: str | None = None
    validity_review: AssessmentValidityReview | None = None
    governance_policy: AssessmentGovernancePolicy | None = None


class TaskFamilyLifecycleUpdateRequest(BaseModel):
    template_lifecycle_status: AssessmentTemplateLifecycleStatus
    change_reason: str


class TaskFamilyReviewRequest(BaseModel):
    decision: str
    review_note: str | None = None


class TaskFamilyActivationRequest(BaseModel):
    variant_count: int = Field(ge=1, le=20)
    authored_content: dict[str, Any]
    source_packs: dict[str, list[SourcePackMaterial]]
    flow_config: NewTaskFamilyFlowConfig
    review_note: str = Field(min_length=1)
