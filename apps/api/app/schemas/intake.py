from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)
from app.schemas.common import organization_id_field
from app.schemas.task_families import NewTaskFamilyFlowConfig


class MaterialHint(BaseModel):
    name: str
    hint: str

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        name = value.strip()
        if (
            not name
            or any(character.isspace() for character in value)
            or "/" in name
            or "\\" in name
            or "." not in name
            or not name.rsplit(".", 1)[0]
            or not name.rsplit(".", 1)[1]
        ):
            raise ValueError(
                "material name must be a basename with an extension and no whitespace"
            )
        return name

    @field_validator("hint")
    @classmethod
    def validate_hint(cls, value: str) -> str:
        hint = value.strip()
        if not hint:
            raise ValueError("material hint must be non-empty")
        return hint


class BusinessContextPackCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    role_focus: str
    role_context: dict[str, Any]
    job_description: str
    core_task_description: str
    materials_hints: list[MaterialHint] = Field(default_factory=list)
    examples: list[str] = Field(default_factory=list)
    constraints: dict[str, Any] = Field(default_factory=dict)


class BusinessContextPackUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    role_focus: str | None = None
    role_context: dict[str, Any] | None = None
    job_description: str | None = None
    core_task_description: str | None = None
    materials_hints: list[MaterialHint] | None = None
    examples: list[str] | None = None
    constraints: dict[str, Any] | None = None
    status: str | None = None


class OperatorFieldProvenance(BaseModel):
    source: Literal["operator_message", "operator_edit"]
    conversation_id: UUID
    turn_id: UUID
    excerpt: str
    recorded_at: datetime


class DefaultAppliedFieldProvenance(BaseModel):
    source: Literal["default_applied"]
    conversation_id: UUID
    turn_id: UUID
    option_id: str
    recorded_at: datetime


class DerivedFromSlotFieldProvenance(BaseModel):
    source: Literal["derived_from_slot"]
    conversation_id: UUID
    turn_id: UUID
    source_path: Literal["role_focus", "core_task_description"]
    excerpt: str
    recorded_at: datetime


FieldProvenance = Annotated[
    OperatorFieldProvenance
    | DefaultAppliedFieldProvenance
    | DerivedFromSlotFieldProvenance,
    Field(discriminator="source"),
]


class PastedDocumentProvenance(BaseModel):
    source: Literal["pasted_document"] = "pasted_document"
    conversation_id: UUID
    turn_id: UUID
    recorded_at: datetime


class PastedDocumentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    raw_text: str


class PastedDocument(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    raw_text: str
    provenance: PastedDocumentProvenance


GeneratorSlotKey = Literal["role_focus", "core_task_description"]


GENERATOR_OPTION_IDS_BY_SLOT = {
    "role_focus": {
        "intake_and_routing",
        "records_and_data_quality",
        "request_triage_and_support",
        "external_research_and_shortlisting",
        "matching_and_recommendation",
        "outreach_and_communications",
    },
    "core_task_description": {
        "route_incoming_requests",
        "verify_intake_facts",
        "reconcile_conflicting_records",
        "shortlist_from_sources",
        "draft_outbound_message",
        "sequence_the_work",
    },
}


# ? G-1 fixes the valid answer shapes but does not ratify validation detail.
INVALID_GENERATOR_TURN_ANSWER_DETAIL = (
    "Generator turn answer must choose one valid option, free text, "
    "or the slot default."
)


class GeneratorConversationTurnCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = ""
    slot_key: GeneratorSlotKey | None = None
    option_id: str | None = None
    use_default: bool = False
    pasted_documents: list[PastedDocumentCreate] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_answer_shape(self) -> GeneratorConversationTurnCreate:
        if self.slot_key is None:
            if self.option_id is not None or self.use_default:
                raise ValueError(INVALID_GENERATOR_TURN_ANSWER_DETAIL)
            return self

        selected_count = sum(
            (
                self.option_id is not None,
                bool(self.content.strip()),
                self.use_default,
            )
        )
        if selected_count != 1:
            raise ValueError(INVALID_GENERATOR_TURN_ANSWER_DETAIL)
        if (
            self.option_id is not None
            and self.option_id
            not in GENERATOR_OPTION_IDS_BY_SLOT[self.slot_key]
        ):
            raise ValueError(INVALID_GENERATOR_TURN_ANSWER_DETAIL)
        return self


class GeneratorConversationTurn(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    content: str = ""
    slot_key: GeneratorSlotKey | None = None
    option_id: str | None = None
    used_default: bool = False
    pasted_documents: list[PastedDocument] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class GeneratorSlotState(BaseModel):
    value: str | None = None
    status: Literal["empty", "confirmed"] = "empty"
    provenance: (
        Annotated[
            OperatorFieldProvenance | DefaultAppliedFieldProvenance,
            Field(discriminator="source"),
        ]
        | None
    ) = None


class GeneratorQuestionOption(BaseModel):
    option_id: str
    label: str
    value: str


class GeneratorNextQuestion(BaseModel):
    slot_key: GeneratorSlotKey
    question_id: str
    prompt: str
    options: list[GeneratorQuestionOption] = Field(min_length=2)
    allow_free_text: bool = True
    free_text_label: str = "Something else"
    free_text_placeholder: str = "Describe it in a sentence."
    default_option_id: str
    default_label: str = "Decide for me"


class GeneratorConversation(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    tenant_id: str = organization_id_field()
    created_by: str
    business_context_pack_id: UUID | None = None
    status: Literal[
        "collecting", "summarized", "sketching", "generating", "closed"
    ] = "collecting"
    turns: list[GeneratorConversationTurn] = Field(default_factory=list)
    slots: dict[GeneratorSlotKey, GeneratorSlotState] = Field(default_factory=dict)
    next_question: GeneratorNextQuestion | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class BusinessContextPack(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    tenant_id: str = organization_id_field()
    name: str
    role_focus: str
    role_context: dict[str, Any] = Field(default_factory=dict)
    job_description: str
    core_task_description: str = ""
    materials_hints: list[MaterialHint] = Field(default_factory=list)
    examples: list[str] = Field(default_factory=list)
    constraints: dict[str, Any] = Field(default_factory=dict)
    field_provenance: dict[str, FieldProvenance] = Field(default_factory=dict)
    status: str = "draft"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class IntakeDraftTaskFamilyRequest(BaseModel):
    variant_count: int | None = Field(
        default=None,
        ge=1,
        le=20,
        description=(
            "Authored generation accepts 1–20 variants per attempt; "
            "model generation accepts 5–20."
        ),
    )
    model_override: str | None = None
    reasoning_effort: str | None = None
    thinking_budget_tokens: int | None = None
    flow_config: NewTaskFamilyFlowConfig | None = None
    generation_mode: Literal["model", "authored"] = "model"
    authored_content: dict[str, Any] | None = None

    @model_validator(mode="after")
    def validate_generation_mode_content(
        self,
    ) -> IntakeDraftTaskFamilyRequest:
        if (
            self.generation_mode == "model"
            and self.variant_count is not None
            and self.variant_count < 5
        ):
            raise ValueError(
                "model generation variant_count must be from 5 to 20"
            )
        if self.generation_mode == "authored" and self.authored_content is None:
            raise ValueError(
                "authored_content is required when generation_mode is authored"
            )
        if self.generation_mode == "authored" and any(
            value is not None
            for value in (
                self.model_override,
                self.reasoning_effort,
                self.thinking_budget_tokens,
            )
        ):
            raise ValueError(
                "model controls are not allowed when generation_mode is authored"
            )
        if self.generation_mode == "model" and self.authored_content is not None:
            raise ValueError(
                "authored_content requires generation_mode authored"
            )
        return self
