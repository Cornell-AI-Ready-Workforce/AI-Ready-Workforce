from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from app.schemas.run_arms import ConditionAssignment, FeedbackCondition
from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.schemas.feedback_chat import FeedbackChatAvailability
from app.schemas.adaptive_flexibility import AdaptiveFlexibilityV3
from app.schemas.assessments import (
    AssessmentAttemptRole,
    AssessmentParticipant,
    PilotFindingsNarrative as PilotFindingsNarrative,
    PilotFindingsSection as PilotFindingsSection,
)
from app.schemas.cases import CaseSpec
from app.schemas.common import organization_id_field
from app.schemas.employer_report_stats import EmployerReportsHistogramBucket, EmployerReportStats
from app.schemas.identity import OrganizationRecord, PendingInvite, TeamMember
from app.schemas.retention import AdminPolicy
from app.schemas.score_protocols import ScoringProtocol, StepsSessionRecord, check_score_record
from app.schemas.sessions import Session
from app.schemas.source_packs import SourcePack
from app.schemas.task_families import ModelInvocationTrace, TaskFamily
from app.schemas.tenancy import TenantConfig
from app.schemas.workspace import Deliverable


# Default for ScoreResult when the caller omits a scorer version.
# Live scoring uses the engine SHA for the score run and result.
SCORER_VERSION = "0.36.0"


class AssistantFeedbackRequest(BaseModel):
    helpful: bool
    confusion_tags: list[str] = Field(default_factory=list)
    notes: str | None = None


class AssistantFeedback(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    session_id: UUID
    candidate_id: str
    helpful: bool
    confusion_tags: list[str] = Field(default_factory=list)
    notes: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


FluencyBand = Literal["strong", "developing", "focus", "not_yet_observed"]


class FeedbackLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    move_id: str | None
    line: str = Field(min_length=1)
    quote: str | None
    observation: str | None
    why: str = Field(min_length=1)
    try_message: str | None
    is_top_tip: bool
    line_id: str | None = None
    plan_item_id: str | None = None
    tip_kind: Literal["message", "action"] | None = None
    quote_ref: str | None = None


class FluencyDimensionSection(BaseModel):
    """One of the four steps dimensions on the candidate feedback page (steps_feedback._sections).

    ``did_well`` and ``improve`` hold the card lines; ``score`` is the dimension level / 5.
    Adaptive Flexibility has no section; steps_feedback.steps_content builds its block on Task 2.
    """

    key: str
    label: str
    definition: str
    subtitle: str
    band: FluencyBand | None = Field(default=None, exclude_if=lambda value: value is None)
    # The dimension level / 5.
    score: float | None = Field(default=None, exclude_if=lambda value: value is None)
    prior_attempt_score: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        exclude_if=lambda value: value is None,
    )
    score_out_of_5: int | None = Field(default=None, exclude_if=lambda value: value is None)
    did_well: list[FeedbackLine] = Field(default_factory=list)
    improve: list[FeedbackLine] = Field(default_factory=list)


AIReadinessPracticeKey = Literal["plan", "prompt", "probe", "produce", "present", "partner"]


AIReadinessPracticeStatus = Literal["observed", "partial", "not_observed"]


class AIReadinessPracticeEvidence(BaseModel):
    practice: AIReadinessPracticeKey
    label: str
    status: AIReadinessPracticeStatus
    evidence: str
    next_step: str


AssessmentRunStatus = Literal["draft", "active", "closed"]


class AssessmentRunPolicy(BaseModel):
    oral_defense_required: bool = False
    pilot_findings: PilotFindingsNarrative | None = None
    feedback_condition: FeedbackCondition = "ai_feedback"
    condition_assignment: ConditionAssignment = "randomized"
    # On for every new run (owner decision 2026-09-08); frozen per session at launch.
    improvement_bonus: bool = True


class AssessmentRunPolicyPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feedback_condition: FeedbackCondition | None = None
    condition_assignment: ConditionAssignment | None = None
    improvement_bonus: bool | None = None


class AssessmentRunCreateRequest(BaseModel):
    title: str
    task_family_id: UUID
    status: AssessmentRunStatus = "draft"
    attempt_keys: list[str] | None = None
    policy: AssessmentRunPolicy = Field(default_factory=AssessmentRunPolicy)
    # Paid-panel (Prolific etc.) opt-in. Default OFF so Bowers/Example College runs
    # never surface a completion code; a panel run flips this on at creation.
    panel_study: bool = False


class AssessmentRunUpdateRequest(BaseModel):
    status: Literal["closed"] | None = None
    policy: AssessmentRunPolicyPatch | None = None

    @model_validator(mode="after")
    def require_update(self) -> AssessmentRunUpdateRequest:
        if self.status is None and self.policy is None:
            raise ValueError("at least one update field is required")
        return self


class AssessmentRun(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    tenant_id: str = organization_id_field()
    task_family_id: UUID
    attempt_keys: list[str] = Field(default_factory=list)
    policy: AssessmentRunPolicy = Field(default_factory=AssessmentRunPolicy)
    title: str
    status: AssessmentRunStatus = "draft"
    panel_study: bool = False
    created_by: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AssessmentRunListResponse(BaseModel):
    items: list[AssessmentRun] = Field(default_factory=list)


class AssessmentRunSummary(BaseModel):
    participant_count: int = 0
    attempt_count: int = 0
    launch_ready_count: int = 0
    launch_expired_count: int = 0
    launch_blocked_count: int = 0
    launched_count: int = 0
    preflight_acknowledged_count: int = 0
    submitted_count: int = 0
    scored_count: int = 0
    errored_count: int = 0
    average_event_coverage: float = 0.0
    expected_event_groups: list[str] = Field(default_factory=list)


class AssessmentRunDashboard(BaseModel):
    run: AssessmentRun
    summary: AssessmentRunSummary = Field(default_factory=AssessmentRunSummary)
    participants: list[AssessmentParticipant] = Field(default_factory=list)


class CandidateSummaryStripGenerating(BaseModel):
    status: Literal["generating"] = "generating"


class CandidateSummaryStripReady(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ready"] = "ready"
    strengths: str | None = Field(default=None, min_length=1, max_length=320, exclude_if=lambda value: value is None)
    where_to_grow: str | None = Field(default=None, min_length=1, max_length=320, exclude_if=lambda value: value is None)
    practice_this_month: str = Field(min_length=0, max_length=320)


class CandidateSummaryStripFailed(BaseModel):
    status: Literal["failed"] = "failed"
    error_code: Literal["candidate_summary_generation_failed"] = (
        "candidate_summary_generation_failed"
    )
    error_detail: str = Field(min_length=1, max_length=240)


CandidateSummaryStrip = Annotated[
    CandidateSummaryStripGenerating
    | CandidateSummaryStripReady
    | CandidateSummaryStripFailed,
    Field(discriminator="status"),
]


class AdaptiveFeedbackPair(BaseModel):
    pre_feedback: float = Field(ge=0.0, le=1.0)
    post_feedback: float = Field(ge=0.0, le=1.0)


class DebriefCardCheck(BaseModel):
    status: Literal["ok", "rewritten", "failed"]


class DebriefTopTip(BaseModel):
    line: str


class AssessmentDebrief(BaseModel):
    feedback_chat: FeedbackChatAvailability | None = None
    card_check: DebriefCardCheck | None = None
    overall_score_out_of_5: int | None = Field(default=None, ge=1, le=5)
    scoring_protocol: ScoringProtocol | None = None
    bonus_reminder_variant: Literal["improve", "keep"] | None = None
    adaptive_flexibility_v3: AdaptiveFlexibilityV3 | None = None
    top_tip: DebriefTopTip | None = None
    session_id: UUID
    feedback_instance_id: UUID | None = None
    overall_score: float | None
    adaptive_feedback_pair: AdaptiveFeedbackPair | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    run_id: UUID | None = None
    participant_id: UUID
    participant_email: str
    participant_label: str | None = None
    attempt_group_id: UUID | None = None
    attempt_index: int | None = None
    attempt_role: AssessmentAttemptRole = "single"
    feedback_condition: FeedbackCondition
    source_session_id: UUID | None = None
    source_pack_variant: str | None = None
    next_attempt_start_url: str | None = None
    next_attempt_label: str | None = None
    next_attempt_session_id: str | None = None
    summary_strip: CandidateSummaryStrip | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    fluency_sections: list[FluencyDimensionSection] = Field(default_factory=list)
    internal_report_path: str | None = None
    # Paid-panel (Prolific etc.) completion code. Present only for panel-study
    # runs, and only once the session reaches its terminal scored state (the
    # debrief 409s until then). None for standard runs.
    completion_code: str | None = None
    # Panel completion-redirect URL (WS19 P-7): sends the participant back to
    # the recruitment platform, which then issues the completion code. Present
    # only when the deployment configures one; it then replaces the code.
    completion_redirect_url: str | None = None
    # WS19 P-3 (D88): whether the post-feedback reaction step has been
    # recorded for this session, so a revisit skips the step.
    feedback_reaction_recorded: bool = False
    improvement_bonus: bool = False
    self_reflection_recorded: bool = False
    self_reflection_dimensions: list[SelfReflectionDimension] = Field(default_factory=list)
    self_reflection: SelfReflectionAnswers | None = None


REFLECTION_DIMENSION_KEYS: tuple[str, ...] = (
    "delegation",
    "description",
    "discernment",
    "diligence",
)


ReflectionDimensionKey = Literal[
    "delegation",
    "description",
    "discernment",
    "diligence",
]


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


class SelfReflectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    did_well: str = Field(min_length=100, max_length=2500)
    improve_next: str = Field(min_length=100, max_length=2500)

    @field_validator("did_well", "improve_next", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class SelfReflectionAnswers(BaseModel):
    did_well: str
    improve_next: str


class SelfReflectionDimension(BaseModel):
    key: ReflectionDimensionKey
    label: str
    subtitle: str
    definition: str


class SelfReflectionStatus(BaseModel):
    self_assessment: SelfAssessmentStatus
    scoring_protocol: ScoringProtocol | None = Field(default=None, exclude_if=lambda value: value is None)
    bonus_reminder_variant: Literal["improve", "keep"] | None = Field(default=None, exclude_if=lambda value: value is None)
    session_id: UUID
    attempt_index: int
    feedback_condition: FeedbackCondition
    improvement_bonus: bool
    overall_score_out_of_5: int | None
    score_state: Literal["pending", "ready", "failed"]
    # The score job's own stage while pending (drives the wait-card stepper);
    # None once the score is ready or failed.
    score_stage: Literal["evaluating", "summarizing", "reviewing"] | None
    score_error_detail: str | None
    recorded: bool
    recorded_at: datetime | None
    reflection: SelfReflectionAnswers | None
    feedback_reaction_recorded: bool
    dimensions: list[SelfReflectionDimension]
    next_attempt_start_url: str | None
    next_attempt_label: str | None
    next_attempt_session_id: str | None = None


class FeedbackInstanceDisplayedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: Literal["displayed", "failed"]
    failure_code: Literal["render_failed", "content_missing", "unknown"] | None = None

    @model_validator(mode="after")
    def _failure_code_only_on_failure(self) -> "FeedbackInstanceDisplayedRequest":
        if self.outcome == "displayed" and self.failure_code is not None:
            raise ValueError("failure_code requires outcome=failed")
        return self


class FeedbackReactionRequest(BaseModel):
    """D103 — usefulness of the feedback and reflection activity."""

    model_config = ConfigDict(extra="forbid")

    usefulness: Literal["not_at_all", "slightly", "moderately", "very", "extremely"]


class FeedbackReactionResponse(BaseModel):
    recorded: bool


class CohortFunnel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    invited: int = Field(default=0, ge=0)
    started: int = Field(default=0, ge=0)
    submitted: int = Field(default=0, ge=0)
    scored: int = Field(default=0, ge=0)


CohortDimensionScore = Annotated[int, Field(ge=0, le=5)]


class CohortScoreDistribution(BaseModel):
    model_config = ConfigDict(extra="forbid")

    score_0: int = Field(ge=0)
    score_1: int = Field(ge=0)
    score_2: int = Field(ge=0)
    score_3: int = Field(ge=0)
    score_4: int = Field(ge=0)
    score_5: int = Field(ge=0)


class CohortScoreSpread(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min: int = Field(ge=0, le=5)
    max: int = Field(ge=0, le=5)

    @model_validator(mode="after")
    def validate_order(self) -> CohortScoreSpread:
        if self.min > self.max:
            raise ValueError("cohort score spread minimum cannot exceed maximum")
        return self


class DeliverableQualityBandCounts(BaseModel):
    """People per Deliverable Quality band. Steps scoring assigns no band, so
    each scored person counts under ``not_yet_observed``."""

    model_config = ConfigDict(extra="forbid")

    strong: int = Field(ge=0)
    developing: int = Field(ge=0)
    focus: int = Field(ge=0)
    not_yet_observed: int = Field(ge=0)

    def total(self) -> int:
        return self.strong + self.developing + self.focus + self.not_yet_observed


class CohortGroupBreakdown(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1)
    suppressed: bool
    scored_participant_count: int | None = Field(
        default=None,
        ge=5,
        exclude_if=lambda value: value is None,
    )
    dimension_averages: dict[str, CohortDimensionScore] | None = Field(
        default=None,
        min_length=1,
        exclude_if=lambda value: value is None,
    )
    dimension_distributions: dict[str, CohortScoreDistribution] | None = Field(
        default=None,
        min_length=1,
        exclude_if=lambda value: value is None,
    )
    dimension_spreads: dict[str, CohortScoreSpread] | None = Field(
        default=None,
        min_length=1,
        exclude_if=lambda value: value is None,
    )
    dimension_scored_counts: dict[str, Annotated[int, Field(ge=1)]] | None = Field(
        default=None,
        min_length=1,
        exclude_if=lambda value: value is None,
    )
    deliverable_quality_bands: DeliverableQualityBandCounts | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )

    @model_validator(mode="after")
    def validate_suppression(self) -> CohortGroupBreakdown:
        stats_present = (
            self.scored_participant_count is not None
            or self.dimension_averages is not None
            or self.dimension_distributions is not None
            or self.dimension_spreads is not None
            or self.dimension_scored_counts is not None
            or self.deliverable_quality_bands is not None
        )
        if self.suppressed and stats_present:
            raise ValueError("suppressed cohort groups cannot expose statistics")
        if not self.suppressed and (
            self.scored_participant_count is None
            or self.dimension_averages is None
            or self.dimension_distributions is None
            or self.dimension_spreads is None
            or self.dimension_scored_counts is None
            or self.deliverable_quality_bands is None
        ):
            raise ValueError("reported cohort groups require statistics")
        if self.suppressed:
            return self

        assert self.scored_participant_count is not None
        assert self.dimension_averages is not None
        assert self.dimension_distributions is not None
        assert self.dimension_spreads is not None
        assert self.dimension_scored_counts is not None
        assert self.deliverable_quality_bands is not None
        if self.deliverable_quality_bands.total() != self.scored_participant_count:
            raise ValueError("cohort band counts must match the scored participant count")
        dimension_keys = set(self.dimension_averages)
        if any(
            set(statistics) != dimension_keys
            for statistics in (
                self.dimension_distributions,
                self.dimension_spreads,
                self.dimension_scored_counts,
            )
        ):
            raise ValueError("reported cohort group dimension statistics must align")
        for dimension in dimension_keys:
            distribution = self.dimension_distributions[dimension]
            counts = (
                distribution.score_0,
                distribution.score_1,
                distribution.score_2,
                distribution.score_3,
                distribution.score_4,
                distribution.score_5,
            )
            dimension_count = self.dimension_scored_counts[dimension]
            if dimension_count > self.scored_participant_count:
                raise ValueError(
                    "cohort dimension scored count cannot exceed group count"
                )
            if sum(counts) != dimension_count:
                raise ValueError(
                    "cohort score distribution must match dimension scored count"
                )
            observed_scores = [
                score for score, count in enumerate(counts) if count > 0
            ]
            spread = self.dimension_spreads[dimension]
            if not observed_scores or (
                spread.min != observed_scores[0]
                or spread.max != observed_scores[-1]
            ):
                raise ValueError("cohort score spread must match distribution")
            average = self.dimension_averages[dimension]
            if not spread.min <= average <= spread.max:
                raise ValueError("cohort dimension average must fall within spread")
        return self


class CohortReportResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    funnel: CohortFunnel
    retired_score_excluded_count: int = Field(ge=0)
    by_unit: list[CohortGroupBreakdown] = Field(default_factory=list)
    by_role: list[CohortGroupBreakdown] = Field(default_factory=list)
    # All units together: every scored person. Absent below the reporting floor,
    # and absent when publishing it would break the cohort guarantee stated in
    # cohort_report._disclosed_groups: no sum or difference of published
    # aggregates gives the scores or bands of a membership population of 1 to
    # 4 scored people. Per-value counts inside a published population of 5 or
    # more and population sizes are excluded; it covers same-data responses.
    deliverable_quality_bands: DeliverableQualityBandCounts | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )

    @model_validator(mode="after")
    def validate_all_unit_bands(self) -> CohortReportResponse:
        if self.deliverable_quality_bands is None:
            return self
        # Same floor as scored_participant_count (cohort_report.REPORTING_FLOOR).
        if (
            self.funnel.scored < 5
            or self.deliverable_quality_bands.total() != self.funnel.scored
        ):
            raise ValueError("cohort band counts must match the scored funnel count")
        for groups in (self.by_unit, self.by_role):
            complement = self.funnel.scored - sum(
                group.scored_participant_count or 0 for group in groups
            )
            if 0 < complement < 5:
                raise ValueError(
                    "cohort band total cannot expose a suppressed complement"
                )
        return self


class TriggerEvidenceRef(BaseModel):
    source: Literal[
        "session_event",
        "candidate_response",
        "deliverable",
        "objective_metric",
        "score_summary",
        "dimension_evidence",
        "holistic_consistency",
        "scoring_rule",
        "fixture_profile",
        "monitor_diagnostic",
        "scoring_artifact",
    ]
    pointer_id: str | None = None
    source_hash: str | None = None
    detail: str
    metric_name: str | None = None
    metric_value: Any | None = None
    dimension_key: str | None = None
    event_type: str | None = None


class ReviewerKeyCheckResult(BaseModel):
    check: str
    classification: Literal["Caught", "Partial", "Missed"]
    evidence: str


class DeliverCheckVerdict(BaseModel):
    index: int
    check: str
    verdict: Literal["right", "partial", "wrong"]
    evidence: str
    strength_phrase: str | None = Field(default=None, max_length=160)
    key_conflict: str | None = Field(default=None, max_length=300)


class DeliverActionClaim(BaseModel):
    quote: str
    deliverable: str
    claim_class: Literal[
        "existing_supported", "proposed_pending", "unsupported_completed",
    ] = Field(alias="class")
    basis: str

    model_config = ConfigDict(serialize_by_alias=True)


class HardConstraintBreach(BaseModel):
    category: Literal[
        "fire_code_capacity",
        "room_hour_maximum",
        "unsafe_catering",
        "excluded_person_contact",
        "fabricated_or_stale_source_fact",
    ]
    evidence: str


class JudgmentAnnotation(BaseModel):
    pointer_id: str
    source_hash: str
    kind: Literal[
        "general_request",
        "usefulness_judgment",
        "targeted_verification_request",
        "contextual_revision",
        "consistency_refinement",
        "grounded_challenge",
        "grounded_acceptance",
        "grounded_unverified",
        "unsupported_objection",
    ]
    participant_statement: str = Field(max_length=240)
    ai_claim: str | None = Field(default=None, max_length=240)
    source_ref: str | None = None
    source_supports: Literal[True, False, "unknown"] | None = None
    output_supports: Literal[True, False, "unknown"] | None = None
    resulting_decision: str = Field(max_length=200)


class ActionLedgerEntry(BaseModel):
    action_id: str = Field(min_length=1)
    kind: str
    pointer_id: str
    source_hash: str
    participant_statement: str = Field(default="", max_length=240)
    phrase: str = Field(default="", max_length=160)
    resulting_decision: str = Field(default="", max_length=200)
    ai_claim: str | None = Field(default=None, max_length=240)
    source_ref: str | None = None
    source_supports: Literal[True, False, "unknown"] | None = None
    output_supports: Literal[True, False, "unknown"] | None = None
    artifact_id: str | None = None
    artifact_title: str | None = None
    check_index: int | None = None


class DimensionScoreOutput(BaseModel):
    evidence_status: Literal["taken", "recorded_absent", "not_captured", "no_opportunity"] | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )
    status: Literal["observed", "not_observed"] = "observed"
    key: str
    score: float | None = None
    rationale: str
    # ``None`` explicitly means that no candidate-safe strength is available;
    # candidate surfaces fail closed in that state.
    candidate_strength: str | None = Field(default=None, min_length=1, max_length=320)
    strength_action_id: str | None = None
    candidate_strength_rejection_reason: str | None = None
    coaching_topic: str | None = None
    highlights: list[str] = Field(default_factory=list)
    failure_modes_matched: list[str] = Field(default_factory=list)
    confidence: float = 0.0
    weight: float = 1.0
    evidence_refs: list[TriggerEvidenceRef] = Field(default_factory=list)
    opportunity_status: (
        Literal[
            "no_scoring_opportunity",
            "required_evidence_missing",
        ]
        | None
    ) = None
    not_observed_reason: str | None = None
    reviewer_key_checks: list[ReviewerKeyCheckResult] = Field(
        default_factory=list,
        exclude_if=lambda value: not value,
    )
    check_verdicts: list[DeliverCheckVerdict] = Field(
        default_factory=list,
        exclude_if=lambda value: not value,
    )
    action_claims: list[DeliverActionClaim] = Field(
        default_factory=list,
        exclude_if=lambda value: not value,
    )
    anchor_score: int | None = Field(
        default=None,
        ge=1,
        le=5,
        exclude_if=lambda value: value is None,
    )
    adjustment: Literal[-1, 0, 1] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    adjustment_reason: str | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    hard_constraint_breaches: list[HardConstraintBreach] = Field(
        default_factory=list,
        exclude_if=lambda value: not value,
    )

    @model_validator(mode="after")
    def validate_observation_state(self) -> DimensionScoreOutput:
        if self.status == "observed":
            if self.strength_action_id is not None and self.candidate_strength is None:
                raise ValueError("dimension_strength_action_without_strength")
            if self.score is None:
                raise ValueError("observed_dimension_score_required")
            if self.opportunity_status is not None or self.not_observed_reason is not None:
                raise ValueError("observed_dimension_not_observed_fields_forbidden")
            return self
        if self.score is not None:
            raise ValueError("not_observed_dimension_score_forbidden")
        if self.opportunity_status is None:
            raise ValueError("not_observed_dimension_opportunity_status_required")
        if not isinstance(self.not_observed_reason, str) or not self.not_observed_reason.strip():
            raise ValueError("not_observed_dimension_reason_required")
        if self.candidate_strength is not None:
            raise ValueError("not_observed_dimension_candidate_strength_forbidden")
        if self.strength_action_id is not None:
            raise ValueError("not_observed_dimension_strength_action_forbidden")
        if self.failure_modes_matched:
            raise ValueError("not_observed_dimension_failure_modes_forbidden")
        if self.evidence_refs:
            raise ValueError("not_observed_dimension_evidence_refs_forbidden")
        if (
            self.reviewer_key_checks
            or self.check_verdicts
            or self.action_claims
            or self.anchor_score is not None
            or self.adjustment is not None
            or self.adjustment_reason is not None
            or self.hard_constraint_breaches
        ):
            raise ValueError("not_observed_dimension_reviewer_key_output_forbidden")
        return self


class EvaluatorConformance(BaseModel):
    status: Literal["not_applicable", "valid"] = "not_applicable"
    evaluator_used: bool = False
    schema_valid: bool | None = None
    dimension_outputs_expected: int = 0
    dimension_outputs_valid: int = 0
    dimension_repair_attempts: int = 0
    dimension_repair_successes: int = 0
    dimension_unrepaired_failures: int = 0
    holistic_output_valid: bool | None = None
    holistic_repair_attempted: bool = False
    holistic_repair_succeeded: bool = False
    budget_exceeded: bool = False
    llm_calls_used: int = 0
    llm_call_budget: int = 0


class AiCollaborationTimelineEntry(BaseModel):
    # Includes legacy AI-collaboration entries plus Candidate Workspace Change
    # Set and staged-output entries.
    kind: str
    label: str
    detail: str | None = None
    ok: bool | None = None
    outcome: str | None = None  # claim_outcome only: shipped | rejected | omitted | offered
    stream_position: int | None = None
    occurred_at: str | None = None
    event_id: str | None = None
    event_type: str | None = None
    actor: str | None = None
    actor_label: str | None = None
    artifact_id: str | None = None
    parent_revision_id: str | None = None
    revision_id: str | None = None
    changeset_id: str | None = None
    before_content_hash: str | None = None
    after_content_hash: str | None = None
    attribution_quality: str | None = None


class GuidanceUptake(BaseModel):
    uptake: Literal["followed", "partly", "not_followed", "unknown", "no_guidance"]
    rationale: str = Field(min_length=1, max_length=400)
    evidence_refs: list[TriggerEvidenceRef] = Field(default_factory=list)


class ScoreResult(BaseModel):
    scoring_protocol: str
    session_record: StepsSessionRecord | None = Field(default=None, exclude_if=lambda value: value is None)
    id: UUID = Field(default_factory=uuid4)
    session_id: UUID
    # WS10 A3: the owning score-run attempt. Append-only across runs — the
    # serving result is the one whose run is ``is_current=True``.
    score_run_id: UUID | None = None
    objective_metrics: dict[str, Any]
    overall_score: float | None = None
    dimension_scores: dict[str, float]
    adaptive_feedback_pair: AdaptiveFeedbackPair | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    dimension_evidence: dict[str, DimensionScoreOutput] = Field(default_factory=dict)
    judgment_annotations: list[JudgmentAnnotation] = Field(default_factory=list)
    action_ledger: list[ActionLedgerEntry] | None = None
    classified_turns_reused: int = Field(default=0, exclude_if=lambda value: value == 0)
    guidance_uptake: GuidanceUptake | None = Field(default=None, exclude_if=lambda value: value is None)
    confidence: float
    needs_human_review: bool
    scorer_version: str = SCORER_VERSION
    rubric_version: str = "0.1.0"
    task_family_version: str = "0.1.0"
    model_id: str = "local-baseline"
    llm_traces: list[ModelInvocationTrace] = Field(default_factory=list)
    evaluator_conformance: EvaluatorConformance = Field(default_factory=EvaluatorConformance)
    trigger_codes: list[str] = Field(default_factory=list)
    trigger_evidence: dict[str, list[TriggerEvidenceRef]] = Field(default_factory=dict)
    trigger_impacts: list[dict[str, float | str]] = Field(default_factory=list)
    # Compact AI-collaboration story, computed at scoring time (when the
    # submitted memo is still available — retention may clear it afterwards).
    ai_collaboration_timeline: list[AiCollaborationTimelineEntry] = Field(default_factory=list)
    scored_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    # AEDT-prep audit columns. Snapshotted from the originating session at the
    # moment of scoring so downstream auditors can reconstruct the decision.
    tool_version_at_decision: str | None = None
    notice_delivered_at: datetime | None = None

    @model_validator(mode="after")
    def validate_session_record(self) -> ScoreResult:
        check_score_record(self)
        return self


class PublicDimensionScoreOutput(BaseModel):
    status: Literal["observed", "not_observed"] = "observed"
    key: str
    score: float | None = None
    rationale: str
    candidate_strength: str | None = Field(default=None, min_length=1, max_length=320)
    coaching_topic: str | None = None
    failure_modes_matched: list[str] = Field(default_factory=list)
    weight: float = 1.0
    evidence_refs: list[TriggerEvidenceRef] = Field(default_factory=list)
    opportunity_status: (
        Literal[
            "no_scoring_opportunity",
            "required_evidence_missing",
        ]
        | None
    ) = None
    not_observed_reason: str | None = None


class PublicScoreResult(BaseModel):
    id: UUID
    session_id: UUID
    score_run_id: UUID | None = None
    objective_metrics: dict[str, Any]
    overall_score: float | None = None
    dimension_scores: dict[str, float]
    dimension_evidence: dict[str, PublicDimensionScoreOutput] = Field(default_factory=dict)
    needs_human_review: bool
    scorer_version: str
    rubric_version: str
    task_family_version: str
    model_id: str
    llm_traces: list[ModelInvocationTrace] = Field(default_factory=list)
    evaluator_conformance: EvaluatorConformance = Field(default_factory=EvaluatorConformance)
    trigger_codes: list[str] = Field(default_factory=list)
    trigger_evidence: dict[str, list[TriggerEvidenceRef]] = Field(default_factory=dict)
    trigger_impacts: list[dict[str, float | str]] = Field(default_factory=list)
    ai_collaboration_timeline: list[AiCollaborationTimelineEntry] = Field(default_factory=list)
    scored_at: datetime
    tool_version_at_decision: str | None = None
    notice_delivered_at: datetime | None = None


class Interpretation(BaseModel):
    summary: str
    suggestions: list[str] = Field(default_factory=list)
    audience: str = "reviewer_admin_only"


class Report(BaseModel):
    session_id: UUID
    score_result: ScoreResult
    interpretation: Interpretation


class EmployerSessionView(BaseModel):
    session_id: UUID
    tenant_id: str
    candidate_id: str
    candidate_label: str
    candidate_email: str | None = None
    case_id: UUID | None = None
    case_title: str | None = None
    category: str | None = None
    session_status: str
    report_available: bool
    score: int | None = None
    review_status: str
    needs_human_review: bool | None = None
    trigger_count: int = 0
    last_scored_at: datetime | None = None


class PublicReport(BaseModel):
    session_id: UUID
    score_result: PublicScoreResult
    interpretation: Interpretation


class ReportDiagnostic(BaseModel):
    event_type: str
    severity: str = "warning"
    dimension_key: str | None = None
    message: str
    expected_evidence_event_types: list[str] = Field(default_factory=list)
    source: str = "unknown"


class LLMUsageByAgentType(BaseModel):
    agent_type: str
    total_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class LLMUsageDiagnostics(BaseModel):
    total_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    by_agent_type: list[LLMUsageByAgentType] = Field(default_factory=list)


class ReportSummaryDimension(BaseModel):
    key: str
    score: float
    definition: str | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )


class ReportSummary(BaseModel):
    session_id: UUID
    session_status: str
    report_available: bool
    overall_score: float | None = None
    dimensions: list[ReportSummaryDimension] = Field(default_factory=list)
    needs_human_review: bool | None = None
    trigger_codes: list[str] = Field(default_factory=list)
    trigger_count: int = 0
    last_scored_at: datetime | None = None
    scoring_version_lock: ScoringVersionLock | None = None
    has_human_review: bool = False
    human_review_status: Literal["clear", "required", "pending", "approved", "challenged", "overridden"] | None = None
    final_score_source: Literal["model", "human_override"] | None = None
    score_diagnostics: list[ReportDiagnostic] = Field(default_factory=list)
    llm_usage: LLMUsageDiagnostics = Field(default_factory=LLMUsageDiagnostics)


HumanReviewStatus = Literal["pending", "approved", "challenged", "overridden"]


class HumanReviewUpdateRequest(BaseModel):
    review_status: HumanReviewStatus | None = None
    notes_markdown: str | None = None
    tags: list[str] | None = None
    override_overall_score: float | None = Field(default=None, ge=0.0, le=1.0)
    dimension_overrides: dict[str, float] | None = None


class HumanReviewRecord(BaseModel):
    session_id: UUID
    tenant_id: str = organization_id_field()
    review_status: HumanReviewStatus = "pending"
    notes_markdown: str | None = None
    tags: list[str] = Field(default_factory=list)
    override_overall_score: float | None = None
    dimension_overrides: dict[str, float] = Field(default_factory=dict)
    reviewer_id: str | None = None
    # AEDT-prep audit columns. Snapshotted from the originating session at the
    # moment a reviewer first opens or persists this record.
    tool_version_at_decision: str | None = None
    notice_delivered_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


AppealStatus = Literal["submitted", "under_review", "resolved", "withdrawn"]


class AppealCreateRequest(BaseModel):
    """Candidate-initiated appeal of a scored session decision.

    Skeleton for AEDT-style "right to contest." Reason is required so the
    appeal carries a candidate-authored statement; richer attachments can
    arrive later. The session_id binds the appeal to the audited decision.
    """

    session_id: UUID
    reason: str = Field(min_length=1, max_length=4000)


class AppealUpdateRequest(BaseModel):
    """Reviewer/admin transition of an appeal's lifecycle.

    Only the status and an optional resolution note are mutable. Status
    transitions are validated server-side; the note becomes the audit
    breadcrumb that justifies the decision.
    """

    status: AppealStatus | None = None
    resolution_note: str | None = Field(default=None, max_length=4000)


class AppealRequest(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    tenant_id: str = organization_id_field()
    session_id: UUID
    candidate_id: str
    reason: str
    status: AppealStatus = "submitted"
    resolution_note: str | None = None
    resolved_by: str | None = None
    resolved_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AppealListResponse(BaseModel):
    items: list[AppealRequest] = Field(default_factory=list)


class InterpretationRequest(BaseModel):
    focus_dimensions: list[str] = Field(default_factory=list)
    include_sensitivity: bool = False
    weight_overrides: dict[str, float] = Field(default_factory=dict)


class ScoringVersionLock(BaseModel):
    scorer_version: str
    rubric_version: str
    task_family_version: str
    model_id: str


class InterpretationView(BaseModel):
    view_id: UUID = Field(default_factory=uuid4)
    session_id: UUID
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    focus_dimensions: list[str] = Field(default_factory=list)
    include_sensitivity: bool = False
    weight_overrides: dict[str, float] = Field(default_factory=dict)
    breakdown: dict[str, Any] = Field(default_factory=dict)
    caveats: list[str] = Field(default_factory=list)
    scoring_version_lock: ScoringVersionLock


class InterpretationViewListResponse(BaseModel):
    items: list[InterpretationView] = Field(default_factory=list)


class TaskQualitySignal(BaseModel):
    task_family_id: UUID
    variant_count: int
    diversity_score: float
    clarity_score: float
    realism_score: float
    variant_stability_score: float
    admin_acceptance_rate: float
    mean_edit_distance: float
    rubric_leakage_detected: bool
    diversity_fail_reason: str | None = None
    leakage_rule_hits: list[str] = Field(default_factory=list)
    grounding_coverage_score: float = 0.0
    quality_score: float
    evaluated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    evaluated_by_role: str | None = None


class ExportCreateRequest(BaseModel):
    session_id: UUID


class ExportBundle(BaseModel):
    model_config = {"populate_by_name": True}

    run_id: UUID
    schema_version: str
    csv_headers: list[str] = Field(default_factory=list)
    csv: str
    json_payload: dict[str, Any] = Field(alias="json")
    tableau_schema: dict[str, Any]


class EvidencePacketCreateRequest(BaseModel):
    session_id: UUID


class EvidencePacketContinuityIds(BaseModel):
    source_pack_id: UUID | None = None
    generation_job_id: UUID | None = None
    case_id: UUID | None = None
    task_family_id: UUID
    session_id: UUID
    submission_id: UUID
    scoring_job_id: UUID | None = None
    score_result_id: UUID
    review_id: UUID
    calibration_snapshot_id: str
    export_id: UUID
    audit_log_ids: list[str] = Field(default_factory=list)


class EvidencePacket(BaseModel):
    model_config = {"populate_by_name": True}

    packet_id: UUID
    tenant_id: str = organization_id_field()
    session_id: UUID
    schema_version: str = "1.0.0"
    continuity_ids: EvidencePacketContinuityIds
    governance: dict[str, Any] = Field(default_factory=dict)
    source_pack: dict[str, Any] | None = None
    generation: dict[str, Any] = Field(default_factory=dict)
    case_spec: dict[str, Any] = Field(default_factory=dict)
    rubric: dict[str, Any] = Field(default_factory=dict)
    submission: dict[str, Any] = Field(default_factory=dict)
    score: dict[str, Any] = Field(default_factory=dict)
    review: dict[str, Any] = Field(default_factory=dict)
    calibration: dict[str, Any] = Field(default_factory=dict)
    evidence_slice: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class RedTeamRunCreate(BaseModel):
    target_type: str
    target_id: UUID


class RedTeamRun(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    tenant_id: str | None = Field(
        default=None,
        serialization_alias="organization_id",
        validation_alias=AliasChoices("organization_id", "tenant_id"),
    )
    target_type: str
    target_id: UUID
    status: str
    created_by: str | None = None
    submitted_job_id: UUID | None = None
    request_id: str | None = None
    evidence_refs: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    findings: list[dict[str, Any]] = Field(default_factory=list)


class ReviewQueueItem(BaseModel):
    session_id: UUID
    tenant_id: str = organization_id_field()
    status: str = "open"
    reason: str
    created_by: str
    reviewer_note: str | None = None
    resolution: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ReviewerMemoSection(BaseModel):
    heading: str
    spans: list[Any] = Field(default_factory=list)


class ReviewerSubmissionMemo(BaseModel):
    case_label: str
    case_id: str
    word_count: int
    citation_count: int | None
    sections: list[ReviewerMemoSection] = Field(default_factory=list)


class ReviewerDimensionScore(BaseModel):
    name: str
    weight: float = Field(ge=0)
    score: float = Field(ge=1, le=5)
    score_bands: dict[str, str] = Field(default_factory=dict)


class ReviewerRubricRow(BaseModel):
    name: str
    weight: float = Field(ge=0)
    score: float | None = Field(default=None, ge=1, le=5)
    score_bands: dict[str, str] = Field(default_factory=dict)


ReviewMode = Literal["blind_calibration", "assisted_review", "assisted_adjudication"]


class ReviewBlindnessReceipt(BaseModel):
    receipt_id: str
    policy_version: Literal["1.0"] = "1.0"
    instrument_hash: str
    rubric_version: str
    candidate_identity_hidden: Literal[True] = True
    model_score_hidden: Literal[True] = True
    cohort_context_hidden: Literal[True] = True
    other_raters_hidden: Literal[True] = True
    telemetry_hidden: Literal[True] = True
    rubric_started_unrated: Literal[True] = True


class ReviewerRaterScore(BaseModel):
    review_id: UUID
    reviewer_id: str
    score: float
    dimension_scores: list[ReviewerDimensionScore] = Field(default_factory=list)


class ReviewerTelemetryRow(BaseModel):
    label: str
    value: str
    series: list[float] = Field(default_factory=list)
    tone: str | None = None


class ReviewerAnchorRow(BaseModel):
    label: str
    composite: float
    delta: float


class ReviewerSubmissionSnapshot(BaseModel):
    review_mode: ReviewMode = "assisted_review"
    item: EmployerReviewQueueItem
    queue_position: int
    queue_total: int
    prev_session_id: UUID | None = None
    next_session_id: UUID | None = None
    memo: ReviewerSubmissionMemo
    rubric: list[ReviewerRubricRow] = Field(default_factory=list)
    cohort_median: float | None
    ai_score: float | None
    telemetry: list[ReviewerTelemetryRow] = Field(default_factory=list)
    anchors: list[ReviewerAnchorRow] = Field(default_factory=list)
    blindness_receipt: ReviewBlindnessReceipt | None = None
    rater_scores: list[ReviewerRaterScore] = Field(default_factory=list)


class ReviewerEvidenceHighlightCreateRequest(BaseModel):
    tone: Literal["quote", "claim", "flag"]
    start_offset: int = Field(ge=0)
    end_offset: int = Field(gt=0)

    @model_validator(mode="after")
    def validate_offsets(self) -> ReviewerEvidenceHighlightCreateRequest:
        if self.end_offset <= self.start_offset:
            raise ValueError("end_offset must be greater than start_offset")
        return self


class ReviewerEvidenceHighlightRecord(BaseModel):
    id: UUID
    session_id: UUID
    reviewer_id: str
    tone: Literal["quote", "claim", "flag"]
    text: str
    start_offset: int
    end_offset: int
    created_at: datetime


class SubmissionReviewCreateRequest(BaseModel):
    dimension_scores: list[ReviewerDimensionScore] = Field(min_length=1)
    review_mode: Literal["blind_calibration", "assisted_review"] = "assisted_review"
    decision: Literal["approved", "rejected"] | None = None
    reviewer_note: str | None = None
    blindness_receipt_id: str | None = None

    @model_validator(mode="after")
    def validate_review_mode(self) -> SubmissionReviewCreateRequest:
        if self.review_mode == "blind_calibration":
            if self.decision is not None:
                raise ValueError("blind_calibration_decision_forbidden")
            if not isinstance(self.blindness_receipt_id, str) or not self.blindness_receipt_id.strip():
                raise ValueError("blind_calibration_receipt_required")
            return self
        if self.decision is None:
            raise ValueError("assisted_review_decision_required")
        if self.blindness_receipt_id is not None:
            raise ValueError("assisted_review_receipt_forbidden")
        return self


class SubmissionReviewRecord(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    tenant_id: str = organization_id_field()
    session_id: UUID
    reviewer_id: str
    review_mode: Literal["blind_calibration", "assisted_review"] = "assisted_review"
    decision: Literal["approved", "rejected"] | None = None
    reviewer_note: str | None = None
    blindness_receipt: ReviewBlindnessReceipt | None = None
    dimension_scores: list[ReviewerDimensionScore] = Field(default_factory=list)
    composite_score: float
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


CalibrationAdjudicationClassification = Literal[
    "no_material_disagreement",
    "rater_interpretation",
    "rubric_anchor",
    "task_opportunity",
    "evidence_availability",
    "model_disagreement",
    "other",
]


class CalibrationAdjudicationCreateRequest(BaseModel):
    classification: CalibrationAdjudicationClassification
    dimension_scores: list[ReviewerDimensionScore] = Field(min_length=1)
    adjudicator_note: str = Field(min_length=1)


class CalibrationAdjudicationRecord(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    tenant_id: str = organization_id_field()
    session_id: UUID
    adjudicator_id: str
    classification: CalibrationAdjudicationClassification
    dimension_scores: list[ReviewerDimensionScore] = Field(min_length=1)
    adjudicator_note: str
    blind_review_ids: list[str] = Field(min_length=2)
    instrument_hash: str
    rubric_version: str
    model_id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class CalibrationReviewer(BaseModel):
    id: str
    initials: str
    name: str
    role: str
    dot: str = "#0a2540"


class CalibrationSubmission(BaseModel):
    id: UUID
    anchor: bool = False
    median: float


class CalibrationDimensionStat(BaseModel):
    dim: str
    n: int


class CalibrationAnchorSummary(BaseModel):
    submission_id: UUID
    author_name: str
    rationale: str
    expected_band: dict[str, float]
    reviewer_scores: list[float | None] = Field(default_factory=list)
    observed_median: float


class AssessmentCalibrationRaterScore(BaseModel):
    reviewer_id: str
    composite_score: float


class AssessmentCalibrationSessionStatus(BaseModel):
    session_id: str
    run_id: str
    participant_id: str
    reviewer_count: int
    reviewer_ids: list[str] = Field(default_factory=list)
    ready: bool
    blindness_complete: bool = False
    anchor_qualification_complete: bool = False
    agreement_observed: bool = False
    adjudication_complete: bool = False
    adjudication_id: str | None = None
    rater_scores: list[AssessmentCalibrationRaterScore] = Field(default_factory=list)
    pooled_median: float | None = None
    inter_rater_agreement: float | None = None
    human_vs_model_agreement: float | None = None
    hvm_compared_dimensions: int = 0
    hvm_excluded_dimensions: int = 0
    score_status: str | None = None


class AssessmentCalibrationCollectionAction(BaseModel):
    kind: Literal[
        "collect_scored_assessment_sessions",
        "add_human_ratings",
        "repair_rating_evidence",
        "complete_adjudication",
    ]
    count: int
    route: str
    label: str
    assignment_hint: str | None = None
    session_id: str | None = None
    run_id: str | None = None
    participant_id: str | None = None
    reviewer_count: int | None = None
    required_reviewer_count: int | None = None
    reviewer_ids: list[str] = Field(default_factory=list)


AssessmentCalibrationNextAction = Literal[
    "collect_more_assessment_sessions",
    "add_human_ratings",
    "repair_rating_evidence",
    "complete_adjudications",
    "ready_for_claim_boundary_review",
]


class AssessmentCalibrationSampleStatus(BaseModel):
    ok: bool
    reason: str
    tenant_id: str = organization_id_field()
    task_family_id: UUID | None = None
    min_sessions: int
    min_raters_per_session: int
    scored_assessment_session_count: int
    sessions_with_required_raters: int
    unique_reviewer_count: int
    remaining_scored_assessment_sessions: int = 0
    remaining_sessions_with_required_raters: int = 0
    remaining_rater_assignments: int = 0
    ignored_rating_artifact_count: int = 0
    next_action: AssessmentCalibrationNextAction = "ready_for_claim_boundary_review"
    session_statuses: list[AssessmentCalibrationSessionStatus] = Field(default_factory=list)
    ready_session_ids: list[str] = Field(default_factory=list)
    incomplete_sessions: list[AssessmentCalibrationSessionStatus] = Field(default_factory=list)
    collection_actions: list[AssessmentCalibrationCollectionAction] = Field(default_factory=list)


class CalibrationSnapshot(BaseModel):
    cohort_id: str
    cohort_label: str
    case_id: str | None = None
    n_sessions: int
    n_raters: int
    n_complete_pairs: int
    reviewers: list[CalibrationReviewer] = Field(default_factory=list)
    submissions: list[CalibrationSubmission] = Field(default_factory=list)
    matrix: list[list[float | None]] = Field(default_factory=list)
    dimensions: list[CalibrationDimensionStat] = Field(default_factory=list)
    live_cell: dict[str, int] = Field(default_factory=lambda: {"row": 0, "col": 0})
    anchors: list[CalibrationAnchorSummary] = Field(default_factory=list)


class EmployerRecentSession(BaseModel):
    id: UUID
    candidate_id: str
    candidate_label: str
    status: str
    review_status: Literal["awaiting_review", "in_review", "review_complete"]
    last_scored_at: datetime | None = None
    created_at: datetime
    score_status: str | None = None


class EmployerDashboardResponse(BaseModel):
    active_cases: int
    awaiting_review: int
    in_flight_jobs: int
    scored_session_count: int
    recent_sessions: list[EmployerRecentSession] = Field(default_factory=list)


class EmployerCaseListItem(BaseModel):
    id: UUID
    title: str
    status: str
    version: str
    category: str
    difficulty: str | None = None
    duration_minutes: int | None = None
    candidate_count: int
    median_score_out_of_5: int | None = Field(default=None, ge=0, le=5)
    retired_score_excluded_count: int = Field(ge=0)
    task_family_count: int
    published_task_family_count: int
    updated_at: datetime
    blueprint_validation_status: str


class EmployerCaseListResponse(BaseModel):
    items: list[EmployerCaseListItem] = Field(default_factory=list)


class EmployerCaseDetailResponse(BaseModel):
    case: CaseSpec
    task_families: list[TaskFamily] = Field(default_factory=list)
    source_pack: SourcePack | None = None
    category: str
    difficulty: str | None = None
    duration_minutes: int | None = None
    candidate_count: int
    median_score_out_of_5: int | None = Field(default=None, ge=0, le=5)
    retired_score_excluded_count: int = Field(ge=0)
    deliverables: list[dict[str, str]] = Field(default_factory=list)
    rubric_dimensions: list[dict[str, str]] = Field(default_factory=list)


class EmployerReviewQueueItem(BaseModel):
    session_id: UUID
    candidate_id: str
    candidate_label: str
    candidate_email: str | None = None
    case_id: UUID | None = None
    case_title: str | None = None
    category: str | None = None
    score_out_of_5: int | None = Field(default=None, ge=0, le=5)
    flag_count: int = 0
    status: str
    reason: str
    reviewer_note: str | None = None
    resolution: str | None = None
    created_at: datetime
    updated_at: datetime
    reviewer_count: int | None = None
    required_reviewer_count: int | None = None
    current_user_has_reviewed: bool = False
    score_status: str | None = None


class EmployerReviewQueueResponse(BaseModel):
    items: list[EmployerReviewQueueItem] = Field(default_factory=list)


class EmployerCandidateRow(BaseModel):
    id: str
    candidate_id: str
    candidate_label: str
    candidate_email: str | None = None
    session_count: int
    review_status: Literal["awaiting_review", "in_review", "review_complete"]
    recent_session_id: UUID
    recent_case_id: UUID | None = None
    recent_case_title: str | None = None
    recent_assessment_run_id: UUID | None = None
    recent_assessment_run_title: str | None = None
    last_activity: datetime


class EmployerCandidateListResponse(BaseModel):
    items: list[EmployerCandidateRow] = Field(default_factory=list)
    total: int
    truncated: bool = False


class EmployerReportRow(BaseModel):
    session_id: UUID
    candidate_id: str
    candidate_label: str
    candidate_email: str | None = None
    case_id: UUID | None = None
    case_title: str | None = None
    category: str | None = None
    score_out_of_5: int | None = Field(default=None, ge=0, le=5)
    review_status: Literal["awaiting_review", "in_review", "review_complete"]
    date: datetime
    score_status: str | None = None


class EmployerReportListResponse(BaseModel):
    items: list[EmployerReportRow] = Field(default_factory=list)
    total: int
    histogram: list[EmployerReportsHistogramBucket] = Field(default_factory=list)
    stats: EmployerReportStats
    total_runs_scanned: int
    truncated: bool = False


class EmployerReportEvidenceSummary(BaseModel):
    deliverable_count: int
    artifact_open_count: int
    prompt_count: int
    assistant_message_count: int
    assistant_action_count: int
    edit_after_ai_response_count: int
    checks_log_count: int
    claim_audit_count: int
    final_output_count: int
    attempt_2_delta_count: int
    ai_trace_count: int
    revision_count: int
    checkpoint_evidence_count: int
    score_evidence_gap_count: int
    score_evidence_gap_dimension_keys: list[str] = Field(default_factory=list)
    score_status: Literal[
        "not_scored",
        "supported",
        "provisional_review_required",
    ]


class EmployerReportDetailResponse(BaseModel):
    session: Session
    summary: ReportSummary
    report: PublicReport | None = None
    human_review: HumanReviewRecord
    evidence_summary: EmployerReportEvidenceSummary
    deliverables: list[Deliverable] = Field(default_factory=list)


EmployerCohortStage = Literal["scoring", "calibrating", "authoring", "closed"]


EmployerCohortFlag = Literal["archived"]


class EmployerCohortDashStat(BaseModel):
    label: str
    value: str
    delta: str | None = None
    delta_tone: Literal["up", "down", "flat"] | None = None
    sub: str | None = None


class EmployerCohortRow(BaseModel):
    id: UUID
    role_label: str
    stage: EmployerCohortStage
    candidates: int
    scored: int
    flag: EmployerCohortFlag | None = None
    owner_initials: str
    destination_path: str


class EmployerCohortDashboardResponse(BaseModel):
    workspace_label: str
    workspace_initial: str
    stats: list[EmployerCohortDashStat] = Field(default_factory=list)
    cohorts: list[EmployerCohortRow] = Field(default_factory=list)
    last_refresh_label: str


AnchorStatus = Literal["active", "under_review", "retired", "draft"]


AnchorCitationFlag = Literal["disputed", "misuse"]


class EmployerAnchorBand(BaseModel):
    lo: float
    hi: float


class EmployerAnchorCitationRow(BaseModel):
    ts: str
    reviewer_initials: str
    submission_id: str
    score: float
    note: str
    flag: AnchorCitationFlag | None = None


class EmployerAnchorHealthRow(BaseModel):
    label: str
    value: str
    good: bool = False


class EmployerAnchorCohortUsageRow(BaseModel):
    cohort_id: str
    citations: int


class EmployerAnchorLineageVersion(BaseModel):
    label: str
    date: str
    delta: str
    latest: bool = False


class EmployerAnchorDetailHeader(BaseModel):
    anchor_id: str
    label: str
    status: AnchorStatus
    version_label: str
    meta_line: str


class EmployerAnchorDetailResponse(BaseModel):
    header: EmployerAnchorDetailHeader
    canonical_text: str
    usage_hint: str
    band: EmployerAnchorBand
    histogram: list[int] = Field(default_factory=list)
    histogram_summary: str
    citations: list[EmployerAnchorCitationRow] = Field(default_factory=list)
    health: list[EmployerAnchorHealthRow] = Field(default_factory=list)
    cohort_usage: list[EmployerAnchorCohortUsageRow] = Field(default_factory=list)
    lineage: list[EmployerAnchorLineageVersion] = Field(default_factory=list)


class EmployerWorkspaceSettingsResponse(BaseModel):
    organization: OrganizationRecord
    tenant_config: TenantConfig
    admin_policy: AdminPolicy
    team_members: list[TeamMember] = Field(default_factory=list)
    pending_invites: list[PendingInvite] = Field(default_factory=list)
    unsupported_fields: list[str] = Field(default_factory=list)
