from __future__ import annotations

from typing import Any, ClassVar, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    Field,
    model_validator,
)


class HtmlWorkSurface(BaseModel):
    """Typed contract for the candidate-facing HTML work surface.

    The wire format is camelCase to match the existing policy.html_work_surface
    payload consumed by the candidate runtime; field aliases handle that.
    """

    title: str
    description: str | None = None
    html: str
    source_id: str = Field(serialization_alias="sourceId")
    min_height: int | None = Field(default=None, serialization_alias="minHeight")
    sha256: str
    allowed_origins: list[str] = Field(default_factory=list, serialization_alias="allowedOrigins")
    sandbox_flags: list[str] = Field(
        default_factory=lambda: ["allow-scripts"],
        serialization_alias="sandboxFlags",
    )
    csp_profile: str = Field(
        default="assessment_sample_locked_v1", serialization_alias="cspProfile"
    )
    postmessage_schema_version: str = Field(
        default="2.0", serialization_alias="postmessageSchemaVersion"
    )
    approved_for_external_dry_run: bool = Field(
        default=False, serialization_alias="approvedForExternalDryRun"
    )


SurfaceMessageType = Literal[
    "aiw.surface.ready",
    "aiw.surface.event",
    "aiw.surface.state_patch",
    "aiw.surface.submission",
    "aiw.surface.validation_error",
]


class SurfaceMessageEnvelope(BaseModel):
    type: SurfaceMessageType
    surface_id: str | None = None
    stage_id: str | None = None
    deliverable_id: str | None = None
    event_name: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    state_patch: dict[str, Any] = Field(default_factory=dict)
    outputs: dict[str, Any] = Field(default_factory=dict)
    final_response: str | None = None
    validation_errors: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_message_shape(self) -> "SurfaceMessageEnvelope":
        if self.type == "aiw.surface.event" and not (self.event_name or "").strip():
            raise ValueError("event_name is required for aiw.surface.event")
        if self.type == "aiw.surface.state_patch" and not self.state_patch:
            raise ValueError("state_patch is required for aiw.surface.state_patch")
        if self.type == "aiw.surface.submission" and not self.outputs and not (self.final_response or "").strip():
            raise ValueError("outputs or final_response is required for aiw.surface.submission")
        if self.type == "aiw.surface.validation_error" and not self.validation_errors:
            raise ValueError("validation_errors is required for aiw.surface.validation_error")
        return self


class SimulationStageSpec(BaseModel):
    id: str
    title: str
    instructions: str = ""
    time_limit_minutes: int | None = None
    expected_events: list[str] = Field(default_factory=list)
    deliverable_refs: list[str] = Field(default_factory=list)


class SimulationWorkspaceBinding(BaseModel):
    workspace_type: str
    stage_ids: list[str] = Field(default_factory=list)
    config_ref: str | None = None


class SimulationMaterialSpec(BaseModel):
    id: str
    material_type: str
    title: str
    source_ref: str | None = None
    # Readable document body for non-tabular materials (e.g. launch notes the case
    # tells the candidate to read). None for tabular/dataset materials, which are
    # read through their dataset preview/SQL instead.
    content: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class SimulationDeliverableSpec(BaseModel):
    id: str
    type: str
    title: str
    required: bool = True
    stage_id: str | None = None
    output_schema: dict[str, Any] = Field(default_factory=dict)


class SimulationAssistantPolicy(BaseModel):
    mode: str = "assessment"
    allowed_help_types: list[str] = Field(default_factory=list)
    blocked_request_types: list[str] = Field(default_factory=list)
    context_keys: list[str] = Field(default_factory=list)


class SimulationRubricEvidenceMap(BaseModel):
    dimension_key: str
    event_refs: list[str] = Field(default_factory=list)
    deliverable_refs: list[str] = Field(default_factory=list)


class SimulationSpecV1(BaseModel):
    APPROVED_RENDERERS: ClassVar[frozenset[str]] = frozenset(
        {
            "materials",
            "native_sql_workspace",
            "native_analysis_workspace",
            "native_dashboard_workspace",
            "native_spreadsheet_workspace",
            "native_bi_workspace",
            "native_slides_workspace",
            "native_oral_workspace",
            "html_activity_adapter",
            "native_response_editor",
        }
    )

    schema_version: Literal["simulation_spec_v1"] = "simulation_spec_v1"
    id: str
    version: str = "0.1.0"
    template_id: str | None = None
    title: str
    role_context: dict[str, Any] = Field(default_factory=dict)
    stages: list[SimulationStageSpec] = Field(default_factory=list)
    workspace_bindings: list[SimulationWorkspaceBinding] = Field(default_factory=list)
    materials: list[SimulationMaterialSpec] = Field(default_factory=list)
    deliverables: list[SimulationDeliverableSpec] = Field(default_factory=list)
    assistant_policy: SimulationAssistantPolicy = Field(default_factory=SimulationAssistantPolicy)
    rubric_evidence_map: list[SimulationRubricEvidenceMap] = Field(default_factory=list)
    renderer_bindings: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_renderer_bindings(self) -> "SimulationSpecV1":
        workspace_types = {
            binding.workspace_type.strip()
            for binding in self.workspace_bindings
            if binding.workspace_type.strip()
        }
        renderer_workspace_types = {workspace_type.strip() for workspace_type in self.renderer_bindings if workspace_type.strip()}
        errors: list[str] = []
        for workspace_type in sorted(workspace_types):
            renderer = self.renderer_bindings.get(workspace_type)
            if not isinstance(renderer, str) or not renderer.strip():
                errors.append(f"renderer_binding_missing:{workspace_type}")
                continue
            if renderer.strip() not in self.APPROVED_RENDERERS:
                errors.append(f"renderer_binding_unapproved:{workspace_type}:{renderer.strip()}")
        for workspace_type in sorted(renderer_workspace_types - workspace_types):
            errors.append(f"renderer_binding_without_workspace:{workspace_type}")
        if errors:
            raise ValueError("; ".join(errors))
        return self


class DeliverableState(BaseModel):
    deliverable_id: UUID | None = None
    deliverable_type: str
    stage_id: str | None = None
    content_markdown: str = ""
    content_json: dict[str, Any] = Field(default_factory=dict)
    artifact_refs: list[str] = Field(default_factory=list)
    artifact_manifest: dict[str, Any] = Field(default_factory=dict)
    status: str = "draft"


class AssistantStageRef(BaseModel):
    id: str
    title: str
    expected_events: list[str] = Field(default_factory=list)
    is_current: bool = False


class AssistantMissingExpectedEventRef(BaseModel):
    stage_id: str
    stage_title: str
    event_type: str
    is_current_stage: bool = False


class AssistantContextSnapshot(BaseModel):
    schema_version: Literal["assistant_context_snapshot_v1"] = "assistant_context_snapshot_v1"
    session_id: UUID
    simulation_spec_id: str | None = None
    simulation_title: str | None = None
    role_context: dict[str, Any] = Field(default_factory=dict)
    current_stage_id: str | None = None
    current_stage_title: str | None = None
    current_stage_instructions: str = ""
    material_refs: list[str] = Field(default_factory=list)
    dataset_schemas: list[str] = Field(default_factory=list)
    assistant_policy: SimulationAssistantPolicy = Field(default_factory=SimulationAssistantPolicy)
    observed_event_types: list[str] = Field(default_factory=list)
    missing_expected_events: list[str] = Field(default_factory=list)
    stage_refs: list[AssistantStageRef] = Field(default_factory=list)
    missing_expected_event_refs: list[AssistantMissingExpectedEventRef] = Field(default_factory=list)
    deliverable_states: list[DeliverableState] = Field(default_factory=list)
    context_keys: list[str] = Field(default_factory=list)
