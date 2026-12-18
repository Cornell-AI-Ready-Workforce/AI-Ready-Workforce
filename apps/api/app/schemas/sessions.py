from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)
from app.schemas.common import organization_id_field
from app.schemas.cowork_brief import SessionReadPolicy
from app.schemas.score_protocols import StepsDimension
from app.schemas.simulation import SimulationSpecV1


class SessionCreate(BaseModel):
    task_family_id: UUID
    candidate_id: str
    attempt_key: str | None = None
    task_variant_id: UUID | None = None
    policy: dict[str, Any] = Field(
        default_factory=lambda: {
            "raw_content_opt_in": False,
            "retention_ttl_days": 90,
            "time_limit_minutes": None,
            "assistant_mode": "assessment",
        }
    )


class Session(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    tenant_id: str = organization_id_field()
    task_family_id: UUID
    candidate_id: str
    status: str = "active"
    is_preview: bool = False
    policy: dict[str, Any] = Field(default_factory=dict)
    # Internal, server-only instrument snapshot. It is persisted by the repository
    # but excluded from every API response so reviewer-only pack content can never
    # leak through the candidate Session contract.
    instrument_snapshot: dict[str, Any] = Field(default_factory=dict, exclude=True)
    simulation_spec_id: str | None = None
    simulation_spec_version: str | None = None
    final_response: str | None = None
    submit_source: Literal["participant", "timebox", "autorevoke", "run_close"] | None = Field(default=None, exclude=True)
    # AEDT-prep audit columns. ``tool_version_at_decision`` snapshots the
    # platform version at session start so a downstream score or human review
    # can be reproduced even if the platform later moves on. ``notice_delivered_at``
    # flips from None → now() the first time a ``notice_acknowledged`` event is
    # ingested, recording when the candidate saw the consent/notice card.
    tool_version_at_decision: str | None = None
    notice_delivered_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class SessionSubmitResponse(Session):
    score_job_id: UUID | None


class SessionDetail(Session):
    policy: SessionReadPolicy = Field(default_factory=dict)
    scenario_slug: str | None
    scoring_dimensions: list[StepsDimension] | None
    next_attempt_session_id: str | None = None
    task_prompt: str
    workspace_modes: list[str] = Field(default_factory=list)
    simulation_spec: SimulationSpecV1 | None = None
    timebox_deadline_at: datetime | None
    timebox_state: Literal["running", "paused", "expired"]
    timebox_remaining_seconds: int | None


class SessionTimeboxResponse(BaseModel):
    timebox_state: Literal["running", "paused", "expired"]
    timebox_deadline_at: datetime | None
    timebox_remaining_seconds: int | None
    time_remaining_minutes: int | None


class EventItem(BaseModel):
    event_type: str
    payload: dict[str, Any] = Field(default_factory=dict)


class CandidatePreflightAcknowledgedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    acknowledged_items: list[str] = Field(default_factory=list, max_length=20)
    checklist_items: list[str] = Field(default_factory=list, max_length=20)
    mode: Literal[
        "practice",
        "assessment",
        "assessment_no_ai",
        "assessment_ai_assisted",
    ] | None = None
    candidate_feedback_visibility: str | None = Field(default=None, max_length=64)
    surface: Literal["cowork_workspace"] | None = None
    assessment_type: str | None = Field(default=None, max_length=64)
    source: str | None = Field(default=None, max_length=64)
    raw_content_opt_in: bool | None = None


class CandidatePreflightAcknowledgedEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_type: Literal["candidate_preflight_acknowledged"]
    payload: CandidatePreflightAcknowledgedPayload = Field(
        default_factory=CandidatePreflightAcknowledgedPayload
    )


class CandidateNoticeAcknowledgedEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_type: Literal["notice_acknowledged"]
    payload: dict[Literal["source"], str] = Field(default_factory=dict)


class CandidatePreflightCompletedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str | None = Field(default=None, max_length=64)


class CandidatePreflightCompletedEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_type: Literal["preflight_completed"]
    payload: CandidatePreflightCompletedPayload = Field(
        default_factory=CandidatePreflightCompletedPayload
    )


class CoworkTourTerminatedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Literal["completed", "skipped", "escaped"]


class CoworkTourTerminatedEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_type: Literal["cowork_tour_terminated"]
    payload: CoworkTourTerminatedPayload


class CandidatePastePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: Literal["composer", "editor"]
    chars: int = Field(strict=True, ge=0)
    lines: int = Field(strict=True, ge=0)
    at_ms_from_start: int = Field(strict=True, ge=0)


class CandidatePasteEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_type: Literal["candidate_paste"]
    payload: CandidatePastePayload


class TabVisibilityPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: Literal["hidden", "visible"]
    at_ms_from_start: int = Field(strict=True, ge=0)


class TabVisibilityEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_type: Literal["tab_visibility_changed"]
    payload: TabVisibilityPayload


class WindowFocusPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: Literal["blurred", "focused"]
    at_ms_from_start: int = Field(strict=True, ge=0)


class WindowFocusEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_type: Literal["window_focus_changed"]
    payload: WindowFocusPayload


CandidateIngressEvent = Annotated[
    CandidatePreflightAcknowledgedEvent
    | CandidateNoticeAcknowledgedEvent
    | CandidatePreflightCompletedEvent
    | CoworkTourTerminatedEvent
    | CandidatePasteEvent
    | TabVisibilityEvent
    | WindowFocusEvent,
    Field(discriminator="event_type"),
]


class EventsIngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[CandidateIngressEvent] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def validate_batch_bytes(self) -> "EventsIngestRequest":
        if len(self.model_dump_json().encode("utf-8")) > 65_536:
            raise ValueError("event batch exceeds 65536 bytes")
        return self


class EventIngestResponse(BaseModel):
    accepted: int


class SessionEvent(BaseModel):
    event_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime


class SessionEventListResponse(BaseModel):
    items: list[SessionEvent] = Field(default_factory=list)
    next_cursor: int | None = None
    limit: int
    total: int


class AssistantMessageRequest(BaseModel):
    message: str
    stage_id: str | None = None
    stage_title: str | None = None
    model_override: str | None = None
    reasoning_effort: str | None = None
    thinking_budget_tokens: int | None = None


class AssistantResponse(BaseModel):
    allowed: bool
    response: str
    policy_reason: str
    policy_decision_code: str | None = None
    policy_version: str | None = None
    blocked_rule_id: str | None = None


SessionMode = Literal["practice", "assessment", "assessment_no_ai", "assessment_ai_assisted"]


class SessionModeRequest(BaseModel):
    mode: SessionMode


class CandidateScoringPreflightResponse(BaseModel):
    status: Literal["ready"]
    detail: str
    event_coverage: float | None = None
    missing_event_groups: list[str] = Field(default_factory=list)
    expected_event_groups: list[str] = Field(default_factory=list)


class SessionSubmitRequest(BaseModel):
    final_response: str | None = None
    primary_deliverable_id: UUID | None = None
