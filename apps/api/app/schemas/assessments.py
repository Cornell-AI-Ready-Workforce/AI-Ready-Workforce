from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID, uuid4

from app.schemas.run_arms import FeedbackCondition
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)
from app.schemas.common import organization_id_field
from app.schemas.email import EmailDelivery


AssessmentAttemptRole = Literal["single", "baseline_evidence", "final_memo"]


class PilotFindingsSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    heading: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=4000)


class PilotFindingsNarrative(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sections: list[PilotFindingsSection] = Field(min_length=5, max_length=5)


class SelfAssessmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rating: int = Field(ge=1, le=5, strict=True)
    comment: str | None = Field(default=None, max_length=2500)

    @field_validator("comment", mode="before")
    @classmethod
    def strip_comment(cls, value: object) -> object:
        return (value.strip() or None) if isinstance(value, str) else value


class SelfAssessmentRecord(BaseModel):
    rating: int
    comment: str | None
    recorded_at: datetime


class SelfAssessmentStatus(BaseModel):
    session_id: UUID
    attempt_index: int
    required: bool
    recorded: SelfAssessmentRecord | None
    study_exit: bool = Field(default=False, exclude_if=lambda value: not value)
    score_state: Literal["pending", "ready", "failed"] | None = Field(default=None, exclude_if=lambda value: value is None)
    overall_score_out_of_5: int | None = Field(default=None, ge=1, le=5, exclude_if=lambda value: value is None)
    completion_redirect_url: str | None = Field(default=None, exclude_if=lambda value: value is None)


class AssessmentParticipantCreateRequest(BaseModel):
    participant_label: str = Field(min_length=1)
    participant_email: str = Field(min_length=3, max_length=255)

    @field_validator("participant_label", mode="before")
    @classmethod
    def strip_participant_label(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class AssessmentParticipantRevokeRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


AssessmentInviteBatchOutcome = Literal["queued", "skipped", "failed"]


AssessmentInviteBatchReason = Literal[
    "existing_delivery",
    "participant_revoked",
    "assessment_already_launched",
    "message_render_failed",
]


class AssessmentInviteBatchResult(BaseModel):
    participant_id: UUID
    participant_label: str
    participant_email: str
    outcome: AssessmentInviteBatchOutcome
    reason: AssessmentInviteBatchReason | None = None
    detail: str | None = None
    delivery: EmailDelivery | None = None


class AssessmentInviteBatchResponse(BaseModel):
    run_id: UUID
    request_id: str
    queued_count: int = 0
    skipped_count: int = 0
    failed_count: int = 0
    results: list[AssessmentInviteBatchResult] = Field(default_factory=list)


class AssessmentParticipant(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    tenant_id: str = organization_id_field()
    run_id: UUID | None = None
    task_family_id: UUID
    is_preview: bool = False
    session_id: UUID | None = None
    participant_label: str
    participant_email: str
    status: str = "not_launched"
    launch_status: str = "ready"
    launch_error_code: str | None = None
    launch_error_detail: str | None = None
    start_url: str | None = None
    internal_report_path: str | None = None
    private_debrief_path: str | None = None
    score_job_id: str | None = None
    failed_score_job_id: str | None = None
    attempt_group_id: UUID | None = None
    attempt_index: int | None = None
    attempt_role: AssessmentAttemptRole = "single"
    source_session_id: UUID | None = None
    source_pack_variant: str | None = None
    feedback_condition: FeedbackCondition | None = None
    launch_metadata: dict[str, Any] = Field(default_factory=dict)
    launch_expires_at: datetime | None = None
    launched_at: datetime | None = None
    preflight_acknowledged_at: datetime | None = None
    submitted_at: datetime | None = None
    scored_at: datetime | None = None
    debrief_viewed_at: datetime | None = None
    revoked_at: datetime | None = None
    revoke_reason: str | None = None
    overall_score: float | None = None
    needs_human_review: bool | None = None
    # L539: the served score is a retired protocol, so the score fields stay empty.
    score_status: str | None = None
    event_coverage: float | None = None
    missing_event_groups: list[str] = Field(default_factory=list)
    last_error_code: str | None = None
    last_error_detail: str | None = None
    email_deliveries: list[EmailDelivery] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AssessmentRunScoreRetryItem(BaseModel):
    session_id: str
    job_id: str


class AssessmentRunScoreRetryResponse(BaseModel):
    run_id: str
    requeued: list[AssessmentRunScoreRetryItem] = Field(default_factory=list)
    remaining_failed: int = 0


class AssessmentLaunchRequest(BaseModel):
    token: str = Field(min_length=8, max_length=256)


CandidateSessionRuntime = Literal["candidate_workspace"]


class CandidateSessionBootstrap(BaseModel):
    session_id: UUID
    candidate_id: str
    organization_id: str
    task_family_id: UUID
    runtime: CandidateSessionRuntime = "candidate_workspace"


class AssessmentLaunchResponse(BaseModel):
    session_id: UUID
    candidate_id: str
    organization_id: str
    participant_id: UUID
    run_id: UUID | None = None
    is_preview: bool = False
    session_start_url: str
    session_bootstrap: CandidateSessionBootstrap


class AuthenticatedAssessmentLaunchResponse(AssessmentLaunchResponse):
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime
    kid: str
    organization_slug: str | None = None


CONNECT_EXTERNAL_ID_PATTERN = r"^[A-Za-z0-9_-]{1,128}$"


class StudyEntryRequest(BaseModel):
    """Pseudonymous CloudResearch Connect IDs from the study-URL arrival."""

    model_config = ConfigDict(extra="forbid")

    participant_id: str = Field(pattern=CONNECT_EXTERNAL_ID_PATTERN)
    assignment_id: str = Field(pattern=CONNECT_EXTERNAL_ID_PATTERN)
    project_id: str = Field(pattern=CONNECT_EXTERNAL_ID_PATTERN)
    org_slug: str | None = Field(default=None, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=63)


class StudyEntryResponse(BaseModel):
    start_url: str


# This is the source for OpenAPI. The CLI and web route also need runtime allowlists.
TryoutKey = Literal["recovery-day", "customer-faq", "public-notice", "customer-complaints"]


class OpenEntryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    org_slug: str | None = Field(default=None, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=63)
    key: TryoutKey | None = None
    visitor_id: str = Field(
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
    )
