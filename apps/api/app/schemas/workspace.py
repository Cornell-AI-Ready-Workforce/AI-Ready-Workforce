from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    Tag,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

from app.content.formats.spec import FormatProfile, STORED_FORMATS
from app.schemas.common import ErrorResponse
from app.schemas.workspace_turn_progress import (
    CandidateWorkspaceConversationAssistantTurnItem,
    CandidateWorkspaceTurnProgress,
)


class Deliverable(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    session_id: UUID
    part_id: UUID | None = None
    deliverable_type: str = "report"
    content_markdown: str = ""
    content_html: str | None = None
    deck_unrenderable: bool = False
    content_json: dict[str, Any] = Field(default_factory=dict)
    embedded_artifacts: list[str] = Field(default_factory=list)
    artifact_manifest: dict[str, Any] = Field(default_factory=dict)
    raw_content_retained: bool = True
    status: str = "draft"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class DeliverableSubmitRequest(BaseModel):
    content_markdown: str
    deliverable_type: str = "report"
    content_json: dict[str, Any] = Field(default_factory=dict)
    embedded_artifacts: list[str] = Field(default_factory=list)
    artifact_manifest: dict[str, Any] = Field(default_factory=dict)


class DeliverableListResponse(BaseModel):
    items: list[Deliverable] = Field(default_factory=list)


# Resolved by the server (app/content/formats); the frontend never detects formats.
WorkspaceFormat = Literal[*STORED_FORMATS]


class CandidateWorkspaceArtifactRevision(BaseModel):
    revision_id: str
    tenant_id: str
    session_id: str
    artifact_id: str
    parent_revision_id: str | None = None
    revision_number: int
    content: Any
    content_hash: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_by_actor: str
    created_by_subject: str | None = None
    creation_reason: str
    created_from_changeset_id: str | None = None
    content_purged_at: datetime | None = None
    created_at: datetime
    format: WorkspaceFormat
    profile: FormatProfile | None
    format_editable: bool
    read_only: bool


class CandidateWorkspaceArtifact(BaseModel):
    artifact_id: str
    tenant_id: str
    session_id: str
    artifact_type: str
    title: str
    status: str
    latest_revision_id: str | None = None
    latest_revision: CandidateWorkspaceArtifactRevision | None = None
    created_by_actor: str
    created_at: datetime
    updated_at: datetime
    format: WorkspaceFormat
    profile: FormatProfile | None
    format_editable: bool
    read_only: bool


class CandidateWorkspaceArtifactListResponse(BaseModel):
    items: list[CandidateWorkspaceArtifact] = Field(default_factory=list)


DeckElementId = Annotated[str, Field(max_length=64, pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]


DeckInlineText = Annotated[str, Field(max_length=32768)]


class DeckSetTextOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["set_text"]
    id: DeckElementId
    html: DeckInlineText
    expected_text: DeckInlineText


DeckFontToken = Annotated[str, Field(pattern=r"^--deck-[\w-]+$")]


class DeckSetFontOperation(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"minProperties": 3})

    kind: Literal["set_font"]
    id: DeckElementId
    family: DeckFontToken | None = None
    size: DeckFontToken | None = None
    weight: DeckFontToken | None = None

    @model_validator(mode="after")
    def validate_font_fields(self) -> DeckSetFontOperation:
        if not self.model_fields_set.intersection({"family", "size", "weight"}):
            raise ValueError("at least one font field is required")
        return self


class DeckInsertSiblingOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["insert_sibling"]
    after_id: DeckElementId
    new_id: DeckElementId
    html: DeckInlineText


class DeckDeleteElementOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["delete_element"]
    id: DeckElementId


DeckOperation = Annotated[
    DeckSetTextOperation | DeckSetFontOperation | DeckInsertSiblingOperation | DeckDeleteElementOperation,
    Field(discriminator="kind"),
]




class CandidateWorkspaceDeckTransactionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_revision_id: UUID
    ops: list[DeckOperation] = Field(min_length=1, max_length=200)
    client_save_id: UUID | None = None


class CandidateWorkspaceArtifactRevisionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_revision_id: UUID
    base_content_hash: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    content: str = Field(max_length=200_000)
    client_save_id: UUID



class CandidateWorkspaceArtifactRevisionRestore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_revision_id: UUID
    base_content_hash: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    client_save_id: UUID


class CandidateWorkspaceArtifactViewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    view_mode: Literal["preview", "source", "history"]
    revision_id: UUID


class CandidateWorkspaceArtifactRevisionCreateResponse(BaseModel):
    artifact: CandidateWorkspaceArtifact


class CandidateWorkspaceArtifactRevisionListResponse(BaseModel):
    items: list[CandidateWorkspaceArtifactRevision] = Field(default_factory=list)


class CandidateWorkspaceChangeSetOperation(BaseModel):
    operation_type: str
    target_artifact_id: str | None = None
    target_artifact_type: str | None = None
    base_revision_id: str | None = None
    operation_payload: dict[str, Any] = Field(default_factory=dict)
    before_preview: str = ""
    after_preview: str = ""
    summary: str = ""
    anchor_relocated: bool = False


class CandidateWorkspaceChangeSet(BaseModel):
    changeset_id: str
    tenant_id: str
    session_id: str
    status: str
    summary: str
    rationale: str
    operations: list[CandidateWorkspaceChangeSetOperation] = Field(default_factory=list)
    created_by_actor: str
    supersedes_changeset_id: str | None = None
    apply_error_code: str | None = None
    created_at: datetime
    decided_at: datetime | None = None
    applied_at: datetime | None = None


class CandidateWorkspaceMessage(BaseModel):
    message_id: str
    tenant_id: str
    session_id: str
    role: str
    body: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    attached_artifact_ids: list[str] = Field(default_factory=list)
    seq: int
    created_by_actor: str
    created_at: datetime

    @model_validator(mode="before")
    @classmethod
    def lift_attached_artifact_ids(cls, data: Any) -> Any:
        # The server stores a message's attached sources in its metadata (L346).
        if isinstance(data, Mapping) and isinstance(data.get("metadata"), Mapping):
            metadata = dict(data["metadata"])
            if "attached_artifact_ids" in metadata:
                return {**data, "attached_artifact_ids": metadata.pop("attached_artifact_ids"), "metadata": metadata}
        return data


class CandidateWorkspaceMessageCreate(BaseModel):
    body: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    attached_artifact_ids: list[str] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def reject_server_owned_metadata(self) -> CandidateWorkspaceMessageCreate:
        if "attached_artifact_ids" in self.metadata:
            raise ValueError("metadata.attached_artifact_ids is server-owned; send attached_artifact_ids")
        return self


class CandidateWorkspaceMessageListResponse(BaseModel):
    items: list[CandidateWorkspaceMessage] = Field(default_factory=list)


class CandidateWorkspaceContextSegment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text_node_id: str = Field(min_length=1, max_length=100)
    start_utf16: int = Field(ge=0)
    end_utf16: int = Field(gt=0)
    quote_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def validate_increasing_range(self) -> CandidateWorkspaceContextSegment:
        if self.end_utf16 <= self.start_utf16:
            raise ValueError("context selection range must be increasing")
        return self


class CandidateWorkspaceContextQuoteSegment(BaseModel):
    """A source_html_v1 selection: the quote and the sha256 of its normalized form (NFC, whitespace runs to one space, trimmed)."""

    model_config = ConfigDict(extra="forbid")

    quote: str = Field(min_length=1, max_length=4_000)
    quote_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


def _segment_kind(value: Any) -> str | None:
    """The segment's tag; None for anything else, which Pydantic refuses (422)."""
    if isinstance(value, CandidateWorkspaceContextQuoteSegment):
        return "quote"
    if isinstance(value, CandidateWorkspaceContextSegment):
        return "text_node"
    if isinstance(value, Mapping):
        return "quote" if "quote" in value else "text_node"
    return None


# A quote segment is accepted only for source_html_v1 revisions; the server checks the pairing.
ContextSegment = Annotated[
    Annotated[CandidateWorkspaceContextSegment, Tag("text_node")]
    | Annotated[CandidateWorkspaceContextQuoteSegment, Tag("quote")],
    Discriminator(_segment_kind),
]


class CandidateWorkspaceContextItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    context_item_id: UUID
    source_kind: Literal["artifact_revision", "assistant_message"]
    source_id: str = Field(min_length=1, max_length=100)
    source_revision_id: UUID | None = None
    source_content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    segments: list[ContextSegment] = Field(
        min_length=1,
        max_length=20,
    )

    @model_validator(mode="after")
    def validate_source_shape(self) -> CandidateWorkspaceContextItemCreate:
        if (self.source_kind == "artifact_revision") != (
            self.source_revision_id is not None
        ):
            raise ValueError("source revision does not match source kind")
        return self


class CandidateWorkspaceContextItem(BaseModel):
    context_item_id: str
    tenant_id: str
    session_id: str
    created_by_subject: str
    source_kind: Literal["artifact_revision", "assistant_message"]
    source_id: str
    source_revision_id: str | None = None
    source_content_hash: str
    segments: list[ContextSegment]
    source_label: str
    resolved_quote: str
    created_at: datetime
    removed_at: datetime | None = None
    consumed_by_request_message_id: str | None = None


class CandidateWorkspaceContextItemListResponse(BaseModel):
    items: list[CandidateWorkspaceContextItem] = Field(default_factory=list)


class CandidateWorkspaceDictationTranscription(BaseModel):
    transcript: str = Field(min_length=1)
    receipt_id: UUID
    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    retention_state: Literal["raw_audio_retained", "raw_audio_not_retained"]


class CandidateWorkspaceAssistantTurnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_message_id: str = Field(min_length=1, max_length=100)
    retry_of_assistant_turn_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
    )


class CandidateWorkspaceAssistantTurnCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_message_id: str = Field(min_length=1, max_length=100)
    retry_of_assistant_turn_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
    )


class CandidateWorkspaceAssistantTurnCancelResponse(BaseModel):
    turn_id: str = Field(min_length=1, max_length=100)
    status: Literal["cancelled", "already_finished"]


class CandidateWorkspaceAssistantMessageTurnResponse(BaseModel):
    kind: Literal["assistant_message"]
    outcome: Literal["completed"] = "completed"
    message: CandidateWorkspaceMessage


class CandidateWorkspaceAssistantChangeSetTurnResponse(BaseModel):
    kind: Literal["change_set"]
    outcome: Literal["completed"] = "completed"
    changeset: CandidateWorkspaceChangeSet


class CandidateWorkspaceAssistantCancelledTurnResponse(BaseModel):
    kind: Literal["cancelled"]
    outcome: Literal["cancelled"] = "cancelled"
    turn_id: str = Field(min_length=1, max_length=100)


class CandidateWorkspaceAssistantTurnRunningResponse(BaseModel):
    kind: Literal["running"]
    turn_id: str = Field(min_length=1, max_length=100)


CandidateWorkspaceAssistantTurnResponse = Annotated[
    CandidateWorkspaceAssistantMessageTurnResponse
    | CandidateWorkspaceAssistantChangeSetTurnResponse
    | CandidateWorkspaceAssistantCancelledTurnResponse,
    Field(discriminator="kind"),
]


CandidateWorkspaceConversationDisplayState = Literal[
    "awaiting_approval",
    "discussion_open",
    "applying",
    "applied",
    "not_applied",
    "replaced",
    "apply_failed",
    "stale",
]


class CandidateWorkspaceConversationMessageItem(BaseModel):
    kind: Literal["message"]
    stream_position: int = Field(ge=1)
    occurred_at: datetime
    message: CandidateWorkspaceMessage


class CandidateWorkspaceChangedArtifact(BaseModel):
    artifact_id: str
    path: str
    created: bool


class CandidateWorkspaceConversationChangeSetItem(BaseModel):
    kind: Literal["change_set"]
    stream_position: int = Field(ge=1)
    occurred_at: datetime
    request_message_id: str
    note: Annotated[str, Field(min_length=1)] | SkipJsonSchema[None] = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    display_state: CandidateWorkspaceConversationDisplayState
    chat_opened_at: datetime | None
    changeset: CandidateWorkspaceChangeSet
    changed_artifacts: list[CandidateWorkspaceChangedArtifact] = Field(default_factory=list)


class CandidateWorkspaceConversationAssistantFailureItem(BaseModel):
    kind: Literal["assistant_failure"]
    stream_position: int = Field(ge=1)
    occurred_at: datetime
    request_message_id: str
    assistant_turn_id: str
    error_code: str
    can_retry: bool


CandidateWorkspaceConversationItem = Annotated[
    CandidateWorkspaceConversationMessageItem
    | CandidateWorkspaceConversationChangeSetItem
    | CandidateWorkspaceConversationAssistantFailureItem
    | CandidateWorkspaceConversationAssistantTurnItem,
    Field(discriminator="kind"),
]


class CandidateWorkspaceConversationActiveTurn(BaseModel):
    request_message_id: str
    assistant_turn_id: str
    started_at: datetime
    progress: CandidateWorkspaceTurnProgress
    retry_of_assistant_turn_id: str | SkipJsonSchema[None] = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )


class CandidateWorkspaceConversationResponse(BaseModel):
    items: list[CandidateWorkspaceConversationItem] = Field(default_factory=list)
    active_turn: CandidateWorkspaceConversationActiveTurn | None


class CandidateWorkspaceProgressStep(BaseModel):
    key: str
    label: str
    state: str
    detail: str | None = None


class CandidateWorkspaceDeliverableSelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact_id: UUID | None


class CandidateWorkspaceLinkedElsewhere(BaseModel):
    artifact_id: str
    deliverable_key: str


class CandidateWorkspaceDeliverableProgress(BaseModel):
    key: str
    label: str
    selected_artifact_id: str | None = None
    selected_artifact_title: str | None = None
    eligible_artifact_ids: list[str] = Field(default_factory=list)
    linked_elsewhere: list[CandidateWorkspaceLinkedElsewhere] = Field(default_factory=list)


class CandidateWorkspaceProgressResponse(BaseModel):
    steps: list[CandidateWorkspaceProgressStep] = Field(default_factory=list)
    deliverables: list[CandidateWorkspaceDeliverableProgress] = Field(default_factory=list)
    time_remaining_minutes: int | None
    timebox_deadline_at: datetime | None
    timebox_state: Literal["running", "paused", "expired"]
    timebox_remaining_seconds: int | None


class CandidateRuntimeProfileResourceLimits(BaseModel):
    cpus: str
    memory: str
    pids: int
    timeout_seconds: int
    tmpfs: str


class CandidateRuntimeProfile(BaseModel):
    profile_id: str
    display_name: str
    network_egress: Literal["deny_by_default"]
    python_packages: list[str] = Field(default_factory=list)
    cli_tools: list[str] = Field(default_factory=list)
    resource_limits: CandidateRuntimeProfileResourceLimits


class OralResponse(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    session_id: UUID
    question_id: str | None = None
    clip_type: str
    duration_ms: int = 0
    mime_type: str
    status: str = "transcribed"
    transcript_text: str
    transcription_model: str
    request_id: str | None = None
    audio_retained: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class OralResponseListResponse(BaseModel):
    items: list[OralResponse] = Field(default_factory=list)


class CandidateWorkspaceDeckRefusalResponse(ErrorResponse):
    error_code: Literal["deck_html_invalid"]
    error_detail: str
    request_id: str
    rule: str
    element_id: DeckElementId | None
    op_kind: Literal["set_text", "set_font", "insert_sibling", "delete_element"] | None


class CandidateWorkspaceStaleRevisionResponse(ErrorResponse):
    error_code: Literal["stale_base_revision"]
    error_detail: str
    request_id: str
    current_revision: CandidateWorkspaceArtifactRevision
