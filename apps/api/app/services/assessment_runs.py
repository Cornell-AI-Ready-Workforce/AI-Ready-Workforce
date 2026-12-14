from __future__ import annotations

import csv
import hmac
import io
import re
from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select

from app.core.candidate_session import CANDIDATE_MUTABLE_SESSION_STATUSES
from app.services.candidate_session_access import require_candidate_session_accessible
from app.core.security import UserContext
from app.db.router import (
    get_session_for_current_tenant,
    get_session_for_tenant,
)
from app.models.events import (
    AuditLogModel,
    EventLogModel,
)
from app.models.jobs import (
    JobRunModel,
)
from app.schemas.contracts import (
    AssessmentDebrief,
    AssessmentRun,
    AssessmentRunPolicy,
    AssessmentRunDashboard,
    AssessmentRunSummary,
    REFLECTION_DIMENSION_KEYS,
    SelfAssessmentRecord,
    SelfAssessmentStatus,
    SelfReflectionDimension,
    SelfReflectionStatus,
)
from app.schemas.assessments import (
    AssessmentLaunchResponse,
    AssessmentParticipant,
    AssessmentRunScoreRetryItem,
    AssessmentRunScoreRetryResponse,
)
from app.schemas.run_arms import (
    FeedbackCondition,
)
from app.schemas.score_protocols import SCORING_PROTOCOL_RETIRED, StepsSessionRecord, frozen_scoring_protocol
from app.schemas.sessions import (
    Session,
)
from app.schemas.email import (
    EmailDelivery,
)
from app.services.fluency_framework import (
    FRAMEWORK_SCORED_KEYS,
    FLUENCY_DIMENSIONS,
)
from app.services.feedback_instances import first_served_feedback
from app.services.score_publication import job_error_fields, score_publication, session_score_publication
from app.services.retired_score_guard import refuse_retired_session
from app.services.assessment_bonus import STEPS_LEVEL_COLUMNS, export_cells
from app.services.steps_feedback import steps_reflection_fields
from app.services.assessment_reflection_values import _event_timestamp, _reflection_answers
from app.services import cohort_report
from app.repositories.runtime import (
    case_repository,
    scoring_repository,
    session_repository,
)
from app.services.reviewer_agreement import (
    HumanVsModelAgreement,
    human_vs_model_agreement,
    inter_rater_agreement,
)
from app.services.cowork_brief import (
    CoworkBriefError,
    compute_cowork_brief_from_snapshot,
)
from app.services.instrument_snapshot import (
    InstrumentSnapshotError,
    build_instrument_snapshot,
)
from app.services.jobs import (
    JobNotFailedPermanentError,
    get_latest_job_for_target,
    score_job_stage,
)
from app.services.job_lifecycle import requeue_permanently_failed_job
from app.services.score_job_lifecycle import ScoringInputUnavailableError
from app.services.email_deliveries import (
    list_assessment_email_deliveries_by_participant_ids,
)
from app.services.exporting import assert_export_headers_safe
from app.services.source_pack_workspace import (
    SourcePackWorkspaceSeedError,
    frozen_instrument_workspace_seed_plan,
    seed_generated_source_pack_workspace,
)
from app.repositories.session_writes import transition_session_status
from app.repositories.store import store
from app.services.assessment_launch_insert import insert_launch_session, require_launchable_family
from app.services.assessment_reentry import require_launch_accessible, seed_reentered_session
from app.services.assessment_runs_assignment import _FEEDBACK_CONDITIONS, _assign_randomized_feedback_condition, launch_feedback_condition
from app.services.assessment_runs_access import (
    _raise_if_participant_revoked,
    assessment_participant_expired,
    freeze_before_autorevoke,
)
from app.services.assessment_runs_attempts import (
    _ensure_next_assessment_attempt,
)
from app.core.assessment_runs_common import (
    ASSESSMENT_ATTEMPT_ROLE_FINAL_MEMO,
    ASSESSMENT_ATTEMPT_ROLE_SINGLE,
    ASSESSMENT_AUTOREVOKE_ACTOR_ID,
    ASSESSMENT_AUTOREVOKE_REASON,
    _now,
    _parse_datetime,
    _timestamp_payload_value,
    logger,
)
from app.services.assessment_runs_preflight import (
    _PREVIEW_FAMILY_STATUSES,
    _inherited_attempt_preflight,
    _session_bootstrap,
    _session_start_url,
    _void_unclaimed_launch_session,
)
from app.services.assessment_runs_protocol import (
    _run_attempt_keys,
)
from app.services.assessment_runs_records import (
    _AssessmentRunClosedDuringMutationError,
    _OrganizationInactiveDuringMutationError,
    _find_participant_by_session,
    _get_run_payload,
    _participant_payload_from_row,
    lock_participant_session_first,
    _participant_payloads,
    _update_active_participant,
    _update_participant_session_fields,
    _void_revoked_session,
)
from app.services.assessment_runs_tokens import (
    _hash_token,
    _launch_lifecycle_fields,
    _launch_link_expired,
    _new_launch_token,
    panel_completion_for_session,
)
# Submit creates the score job. The age gate gives submit time to finish before
# recovery checks for a missing job.
ASSESSMENT_SCORE_HEAL_MIN_SUBMITTED_AGE_SECONDS = 240
ROLE_CONTEXT_EXPORT_FIELDS = (
    "role",
    "domain_familiarity",
    "ai_use_frequency",
    "task_familiarity",
)
ASSESSMENT_EVENT_GROUPS: dict[str, tuple[str, ...]] = {
    "preflight_acknowledged": ("candidate_preflight_acknowledged",),
    "session_started": ("session_started",),
    "data_check": ("sql_query_run", "python_code_run", "analysis_r_run", "r_code_run"),
    "dashboard_action": (
        "dashboard_action",
        "dashboard_filter_applied",
        "dashboard_view_changed",
        "dashboard_annotation_added",
    ),
    "copilot_invoked": ("copilot_invoked", "ai_prompt_sent"),
    "assistant_interaction": (
        "assistant_message",
        "assistant_blocked",
        "changeset_allowed",
        "changeset_applied",
    ),
    "session_submitted": ("session_submitted",),
}
ASSESSMENT_EXPORT_CSV_HEADER = [
    "run_id",
    "run_title",
    "task_family_id",
    "attempt_keys",
    "run_status",
    "participant_id",
    "attempt_group_id",
    "attempt_index",
    "attempt_role",
    "source_session_id",
    "source_pack_variant",
    "feedback_condition",
    "task1_overall_5dim",
    "task2_overall_5dim",
    "bonus_status",
    "participant_status",
    "launch_status",
    "launch_error_code",
    "launch_error_detail",
    "launch_expires_at",
    "completion_status",
    "score_available",
    "role",
    "unit",
    "function",
    "domain_familiarity",
    "ai_use_frequency",
    "task_familiarity",
    *[f"{dimension.key}_score" for dimension in FLUENCY_DIMENSIONS],
    "event_coverage",
    "missing_event_groups",
    "last_error_code",
    "last_error_detail",
    "session_id",
    "score_job_id",
    "launched_at",
    "preflight_acknowledged_at",
    "submitted_at",
    "scored_at",
    "inter_rater_agreement",
    "human_vs_model_agreement",
    "hvm_compared_dimensions",
    "hvm_excluded_dimensions",
    "private_debrief_path",
    "internal_report_path",
    "task1_overall_shown",
    "task2_overall_shown",
    "scoring_protocol",
    *STEPS_LEVEL_COLUMNS,
    "score_status",
]


def _source_feedback_launch(
    participant_payload: dict[str, Any],
    *,
    tenant_id: str,
    candidate_id: str,
) -> AssessmentLaunchResponse:
    source_session_id = UUID(str(participant_payload["source_session_id"]))
    source_session = session_repository.get_session(source_session_id)
    source_participant = _find_participant_by_session(
        source_session_id,
        tenant_id=tenant_id,
    )
    source_candidate_id = str(
        (source_participant.get("launch_metadata") or {}).get("candidate_id") or ""
    )
    if (
        source_session is None
        or source_session.tenant_id != tenant_id
        or source_session.candidate_id != candidate_id
        or not hmac.compare_digest(source_candidate_id, candidate_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="assessment session is unavailable for this participant",
        )

    return AssessmentLaunchResponse(
        session_id=source_session_id,
        candidate_id=candidate_id,
        organization_id=tenant_id,
        participant_id=UUID(str(source_participant["id"])),
        run_id=UUID(str(source_participant["run_id"])),
        session_start_url=(
            f"/session/{source_session_id}/reflection"
            if _session_feedback_condition(source_session) == "self_reflection"
            else f"/session/{source_session_id}/feedback"
        ),
        session_bootstrap=_session_bootstrap(
            session_id=source_session_id,
            candidate_id=candidate_id,
            tenant_id=tenant_id,
            task_family_id=source_session.task_family_id,
        ),
    )


def persist_assessment_score_job(
    session_id: UUID,
    *,
    tenant_id: str,
    score_job_id: UUID | str,
) -> None:
    _update_participant_session_fields(
        session_id,
        tenant_id=tenant_id,
        updates={"score_job_id": str(score_job_id)},
    )


def persist_assessment_scored(
    session_id: UUID,
    *,
    tenant_id: str,
    scored_at: datetime | str,
    score_job_id: UUID | str | None = None,
) -> None:
    updates: dict[str, Any] = {"scored_at": _timestamp_payload_value(scored_at)}
    if score_job_id is not None:
        updates["score_job_id"] = str(score_job_id)
    _update_participant_session_fields(session_id, tenant_id=tenant_id, updates=updates)


def _private_debrief_path(session_id: UUID | str | None) -> str | None:
    if session_id is None:
        return None
    return f"/session/{session_id}/feedback"


def _internal_report_path(session_id: UUID | str | None) -> str | None:
    if session_id is None:
        return None
    return f"/reports/{session_id}"


_SESSION_LOOKUP_UNSET = object()


def _participant_status(
    payload: dict[str, Any],
    *,
    session: Session | None | object = _SESSION_LOOKUP_UNSET,
    report: Any = _SESSION_LOOKUP_UNSET,
) -> str:
    if payload.get("revoked_at"):
        return "revoked"
    session_id = payload.get("session_id")
    if not session_id:
        if _launch_link_expired(payload):
            return "link_expired"
        return "not_launched"
    if report is _SESSION_LOOKUP_UNSET:
        report = scoring_repository.get_reports(
            {UUID(str(session_id))}, tenant_id=payload["organization_id"],
        ).get(UUID(str(session_id)))
    if score_publication(score_available=report is not None).score_available:
        return "scored"
    if session is _SESSION_LOOKUP_UNSET:
        session = session_repository.get_session(UUID(str(session_id)))
    if session is not None and session.status == "submitted":
        return "submitted"
    return "active"


def _first_event_timestamp(events: list[dict[str, Any]], event_type: str) -> datetime | None:
    timestamps = [
        timestamp
        for event in events
        if str(event.get("event_type", "")) == event_type
        for timestamp in [_event_timestamp(event)]
        if timestamp is not None
    ]
    return min(timestamps) if timestamps else None


def _event_coverage(events: list[dict[str, Any]]) -> tuple[float, list[str]]:
    event_groups = ASSESSMENT_EVENT_GROUPS
    observed_event_types = {str(event.get("event_type", "")) for event in events}
    missing = [
        group
        for group, event_types in event_groups.items()
        if not any(event_type in observed_event_types for event_type in event_types)
    ]
    satisfied_count = len(event_groups) - len(missing)
    return round(satisfied_count / len(event_groups), 3), missing


def assessment_event_coverage(events: list[dict[str, Any]]) -> tuple[float, list[str]]:
    return _event_coverage(events)


def assessment_expected_event_groups() -> list[str]:
    return list(ASSESSMENT_EVENT_GROUPS)


def _latest_score_job_for_session(*, session_id: UUID, tenant_id: str, preferred_job_id: str | None = None) -> dict[str, Any] | None:
    if preferred_job_id:
        try:
            preferred = store.job_runs.get(UUID(str(preferred_job_id)))
        except ValueError:
            preferred = None
        if preferred is not None and preferred.get("tenant_id") == tenant_id:
            return preferred

    candidates = store.job_runs.values_where(
        tenant_id=tenant_id, job_type="score", target_type="session", target_id=str(session_id),
    )
    return max(candidates, key=lambda item: str(item.get("created_at") or "")) if candidates else None


def _participant_from_payload(
    payload: dict[str, Any],
    *,
    start_url: str | None = None,
    score_job_id: str | None = None,
    failed_score_job_id: str | None = None,
    submitted_at: datetime | str | None = None,
    scored_at: datetime | str | None = None,
    preflight_acknowledged_at: datetime | None = None,
    overall_score: float | None = None,
    needs_human_review: bool | None = None,
    score_status: str | None = None,
    event_coverage: float | None = None,
    missing_event_groups: list[str] | None = None,
    last_error_code: str | None = None,
    last_error_detail: str | None = None,
    feedback_condition: str | None = None,
    participant_status: str | None = None,
    run_closed: bool | None = None,
    email_deliveries_by_participant_id: (
        dict[UUID, list[EmailDelivery]] | None
    ) = None,
) -> AssessmentParticipant:
    participant_id = UUID(str(payload["id"]))
    session_id = payload.get("session_id")
    is_revoked = bool(payload.get("revoked_at"))
    launch_status, launch_error_code, launch_error_detail = _launch_lifecycle_fields(payload, run_closed=run_closed)
    return AssessmentParticipant(
        id=participant_id,
        tenant_id=payload["organization_id"],
        run_id=UUID(payload["run_id"]) if payload.get("run_id") else None,
        task_family_id=UUID(payload["task_family_id"]),
        is_preview=bool(payload.get("is_preview")),
        session_id=UUID(session_id) if session_id else None,
        participant_label=payload["participant_label"],
        participant_email=payload["participant_email"],
        status=participant_status or _participant_status(payload),
        launch_status=launch_status,
        launch_error_code=launch_error_code,
        launch_error_detail=launch_error_detail,
        start_url=start_url,
        internal_report_path=_internal_report_path(session_id),
        private_debrief_path=_private_debrief_path(session_id),
        score_job_id=score_job_id or payload.get("score_job_id"),
        failed_score_job_id=failed_score_job_id,
        attempt_group_id=UUID(str(payload["attempt_group_id"])) if payload.get("attempt_group_id") else None,
        attempt_index=int(payload["attempt_index"]) if payload.get("attempt_index") is not None else None,
        attempt_role=str(payload.get("attempt_role") or ASSESSMENT_ATTEMPT_ROLE_SINGLE),
        source_session_id=UUID(str(payload["source_session_id"])) if payload.get("source_session_id") else None,
        source_pack_variant=str(payload["source_pack_variant"]) if payload.get("source_pack_variant") else None,
        feedback_condition=feedback_condition,
        launch_metadata=payload.get("launch_metadata") or {},
        launch_expires_at=payload.get("launch_expires_at"),
        launched_at=payload.get("launched_at"),
        preflight_acknowledged_at=preflight_acknowledged_at,
        submitted_at=None if is_revoked else submitted_at or payload.get("submitted_at"),
        scored_at=None if is_revoked else scored_at or payload.get("scored_at"),
        debrief_viewed_at=payload.get("debrief_viewed_at"),
        revoked_at=payload.get("revoked_at"),
        revoke_reason=payload.get("revoke_reason"),
        overall_score=None if is_revoked else overall_score,
        needs_human_review=None if is_revoked else needs_human_review,
        score_status=None if is_revoked else score_status,
        event_coverage=None if is_revoked else event_coverage,
        missing_event_groups=[] if is_revoked else missing_event_groups or [],
        last_error_code=None if is_revoked else last_error_code,
        last_error_detail=None if is_revoked else last_error_detail,
        email_deliveries=(
            email_deliveries_by_participant_id or {}
        ).get(
            participant_id,
            [],
        ),
        created_at=payload["created_at"],
        updated_at=payload["updated_at"],
    )


def _participant_with_runtime_fields(
    payload: dict[str, Any],
    *,
    tenant_id: str,
    session: Session | None | object = _SESSION_LOOKUP_UNSET,
    runtime: dict[str, Any] | None = None,
    run_closed: bool | None = None,
    email_deliveries_by_participant_id: (
        dict[UUID, list[EmailDelivery]] | None
    ) = None,
) -> AssessmentParticipant:
    session_id_value = payload.get("session_id")
    if not session_id_value:
        return _participant_from_payload(
            payload,
            run_closed=run_closed,
            email_deliveries_by_participant_id=(
                email_deliveries_by_participant_id
            ),
        )

    session_id = UUID(str(session_id_value))
    if session is _SESSION_LOOKUP_UNSET:
        session = session_repository.get_session(session_id)
    events = runtime["events"] if runtime is not None else session_repository.list_events(session_id)
    coverage, missing_event_groups = _event_coverage(events)
    submitted_at = _first_event_timestamp(events, "session_submitted")
    # A retired summary (L539) keeps scored_at, holds no score and sets the row's score_status.
    report = runtime["report"] if runtime is not None else scoring_repository.get_reports(
        {session_id}, tenant_id=tenant_id,
    ).get(session_id)
    scored_at = report.score_result.scored_at if report is not None else None
    overall_score = report.score_result.overall_score if report is not None else None
    needs_human_review = report.score_result.needs_human_review if report is not None else None
    score_job = runtime["score_job"] if runtime is not None else _latest_score_job_for_session(
        session_id=session_id,
        tenant_id=tenant_id,
        preferred_job_id=payload.get("score_job_id"),
    )
    if runtime is not None:
        failed_score_job_id = runtime["failed_score_job_id"]
    else:
        latest_score_job = get_latest_job_for_target(
            tenant_id, target_type="session", target_id=str(session_id), job_type="score",
        )
        failed_score_job_id = (
            str(latest_score_job.job_id)
            if latest_score_job is not None and latest_score_job.status == "failed_permanent" else None
        )
    last_error_code, last_error_detail = job_error_fields(score_job)
    return _participant_from_payload(
        payload,
        score_job_id=(
            str(score_job["id"])
            if score_job is not None and score_job.get("id")
            else None
        ),
        failed_score_job_id=failed_score_job_id,
        submitted_at=submitted_at,
        scored_at=scored_at,
        preflight_acknowledged_at=_first_event_timestamp(events, "candidate_preflight_acknowledged"),
        overall_score=overall_score,
        needs_human_review=needs_human_review,
        score_status=SCORING_PROTOCOL_RETIRED if report is not None and report.score_result.retired else None,
        event_coverage=coverage,
        missing_event_groups=missing_event_groups,
        last_error_code=last_error_code,
        last_error_detail=last_error_detail,
        feedback_condition=(
            session.policy.get("feedback_condition")
            if session is not None and isinstance(session.policy, dict)
            else None
        ),
        participant_status=_participant_status(
            payload,
            session=session,
            report=report,
        ),
        email_deliveries_by_participant_id=(
            email_deliveries_by_participant_id
        ),
    )


def _dashboard_summary(participants: list[AssessmentParticipant]) -> AssessmentRunSummary:
    groups: dict[UUID, list[AssessmentParticipant]] = {}
    for participant in participants:
        group_id = participant.attempt_group_id or participant.id
        groups.setdefault(group_id, []).append(participant)

    def candidate_count(predicate) -> int:
        return sum(
            1
            for attempts in groups.values()
            if any(predicate(participant) for participant in attempts)
        )

    coverage_values = [
        participant.event_coverage
        for participant in participants
        if participant.status != "revoked" and participant.event_coverage is not None
    ]
    average_event_coverage = round(sum(coverage_values) / len(coverage_values), 3) if coverage_values else 0.0
    return AssessmentRunSummary(
        participant_count=len(groups),
        attempt_count=len(participants),
        launch_ready_count=candidate_count(
            lambda participant: participant.launch_status == "ready"
        ),
        launch_expired_count=candidate_count(
            lambda participant: participant.launch_status == "expired"
        ),
        launch_blocked_count=candidate_count(
            lambda participant: participant.launch_status == "blocked"
        ),
        launched_count=candidate_count(
            lambda participant: participant.session_id is not None
        ),
        preflight_acknowledged_count=candidate_count(
            lambda participant: participant.preflight_acknowledged_at is not None
        ),
        submitted_count=candidate_count(
            lambda participant: participant.status != "revoked"
            and (
                participant.submitted_at is not None
                or participant.status in {"submitted", "scored"}
            )
        ),
        scored_count=candidate_count(
            lambda participant: participant.status != "revoked"
            and (
                participant.scored_at is not None
                or participant.status == "scored"
            )
        ),
        errored_count=candidate_count(
            lambda participant: participant.last_error_code is not None
        ),
        average_event_coverage=average_event_coverage,
        expected_event_groups=assessment_expected_event_groups(),
    )


def _bool_cell(value: bool) -> str:
    return "true" if value else "false"


def _datetime_cell(value: datetime | None) -> str:
    return value.isoformat() if value is not None else ""


def _coverage_cell(value: float | None) -> str:
    return f"{value:.3f}" if value is not None else ""


def _agreement_cell(value: float | None) -> str:
    return f"{value:.3f}" if value is not None else ""


def _count_cell(value: int | None) -> str:
    return str(value) if value is not None else ""


def _role_context_cells(participant: AssessmentParticipant) -> dict[str, str]:
    if participant.session_id is None:
        return {field: "" for field in ROLE_CONTEXT_EXPORT_FIELDS}
    session = session_repository.get_session(participant.session_id)
    role_context = session.policy.get("role_context") if session is not None else None
    if not isinstance(role_context, dict):
        role_context = {}
    return {
        field: str(role_context.get(field) or "")
        for field in ROLE_CONTEXT_EXPORT_FIELDS
    }


def _submission_review_payloads(session_id: UUID, tenant_id: str) -> list[dict[str, Any]]:
    return [
        payload
        for payload in store.submission_reviews.values_where(tenant_id=tenant_id, session_id=str(session_id))
        if payload.get("tenant_id") == tenant_id and str(payload.get("session_id")) == str(session_id)
    ]


def _inter_rater_agreement_for_session(session_id: UUID, tenant_id: str) -> float | None:
    return inter_rater_agreement(_submission_review_payloads(session_id, tenant_id))


def _human_vs_model_agreement_for_session(session_id: UUID, tenant_id: str) -> HumanVsModelAgreement | None:
    reviews = _submission_review_payloads(session_id, tenant_id)
    if not reviews:
        return None
    report = scoring_repository.get_report(session_id)
    if report is None:
        return None
    return human_vs_model_agreement(reviews, report.score_result.dimension_scores)


def _function_cell(row: cohort_report.CohortParticipantRow | None) -> str:
    if row is None:
        return ""
    if row.unit != cohort_report.UNSPECIFIED_GROUP:
        return row.unit
    return row.role


def _dimension_score_cells(
    row: cohort_report.CohortParticipantRow | None,
) -> dict[str, str]:
    scores = row.dimension_scores if row is not None else {}
    return {
        f"{dimension.key}_score": (
            str(cohort_report.display_dimension_score(scores[dimension.key]))
            if dimension.key in scores
            else ""
        )
        for dimension in FLUENCY_DIMENSIONS
    }


def _export_row(
    run: AssessmentRun,
    participant: AssessmentParticipant,
    cohort_row: cohort_report.CohortParticipantRow | None,
) -> dict[str, str]:
    retired = participant.score_status == SCORING_PROTOCOL_RETIRED
    score_available = (
        participant.status != "revoked"
        and (participant.scored_at is not None or participant.status == "scored")
        and not retired
    )
    if score_available and (
        cohort_row is None
        or any(key not in cohort_row.dimension_scores for key in FRAMEWORK_SCORED_KEYS)
    ):
        report = scoring_repository.get_report(participant.session_id)
        if (
            report is None or cohort_row is None
            or any(key not in cohort_row.dimension_scores for key in report.score_result.dimension_scores)
        ):
            raise cohort_report.CohortReportStateError(
                "scored participant is missing required cohort dimension data"
            )
    inter_rater_agreement = (
        _inter_rater_agreement_for_session(participant.session_id, run.tenant_id)
        if participant.session_id is not None and score_available
        else None
    )
    human_vs_model_result = (
        _human_vs_model_agreement_for_session(participant.session_id, run.tenant_id)
        if participant.session_id is not None and score_available
        else None
    )
    role_context_cells = _role_context_cells(participant)
    return {
        "run_id": str(run.id),
        "run_title": run.title,
        "task_family_id": str(run.task_family_id),
        "attempt_keys": ";".join(run.attempt_keys),
        "run_status": run.status,
        "participant_id": str(participant.id),
        "attempt_group_id": str(participant.attempt_group_id) if participant.attempt_group_id is not None else "",
        "attempt_index": str(participant.attempt_index) if participant.attempt_index is not None else "",
        "attempt_role": participant.attempt_role,
        "source_session_id": str(participant.source_session_id) if participant.source_session_id is not None else "",
        "source_pack_variant": participant.source_pack_variant or "",
        "feedback_condition": participant.feedback_condition or "",
        "participant_status": participant.status,
        "launch_status": participant.launch_status,
        "launch_error_code": participant.launch_error_code or "",
        "launch_error_detail": participant.launch_error_detail or "",
        "launch_expires_at": _datetime_cell(participant.launch_expires_at),
        "completion_status": participant.status,
        "score_available": _bool_cell(score_available),
        **role_context_cells,
        "function": _function_cell(cohort_row),
        **_dimension_score_cells(None if retired else cohort_row),
        "event_coverage": _coverage_cell(participant.event_coverage),
        "missing_event_groups": ";".join(participant.missing_event_groups),
        "last_error_code": participant.last_error_code or "",
        "last_error_detail": participant.last_error_detail or "",
        "session_id": str(participant.session_id) if participant.session_id is not None else "",
        "score_job_id": participant.score_job_id or "",
        "launched_at": _datetime_cell(participant.launched_at),
        "preflight_acknowledged_at": _datetime_cell(participant.preflight_acknowledged_at),
        "submitted_at": _datetime_cell(participant.submitted_at),
        "scored_at": _datetime_cell(participant.scored_at) if score_available else "",
        "inter_rater_agreement": _agreement_cell(inter_rater_agreement),
        "human_vs_model_agreement": _agreement_cell(
            human_vs_model_result.agreement if human_vs_model_result is not None else None
        ),
        "hvm_compared_dimensions": _count_cell(
            human_vs_model_result.compared_dimensions if human_vs_model_result is not None else None
        ),
        "hvm_excluded_dimensions": _count_cell(
            human_vs_model_result.excluded_dimensions if human_vs_model_result is not None else None
        ),
        "private_debrief_path": participant.private_debrief_path or "",
        "internal_report_path": participant.internal_report_path or "",
        "score_status": participant.score_status or "",
    }


def assessment_run_export_csv(*, run_id: UUID, tenant_id: str) -> str:
    dashboard = get_assessment_dashboard(run_id=run_id, tenant_id=tenant_id)
    cohort_rows = {
        row.session_id: row
        for row in cohort_report.load_cohort_participant_rows(tenant_id)
    }
    assert_export_headers_safe(ASSESSMENT_EXPORT_CSV_HEADER)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=ASSESSMENT_EXPORT_CSV_HEADER, lineterminator="\n")
    writer.writeheader()
    cells = export_cells(dashboard, tenant_id=tenant_id)
    for participant in dashboard.participants:
        writer.writerow(
            {**_export_row(
                dashboard.run,
                participant,
                cohort_rows.get(str(participant.session_id)),
            ), **cells[participant.id]}
        )
    return buffer.getvalue()


def _dashboard_runtime(participants: list[dict], tenant_id: str) -> dict[str, dict]:
    session_ids = {str(row["session_id"]) for row in participants if row.get("session_id")}
    if not session_ids:
        return {}
    reports = scoring_repository.get_reports(session_ids, tenant_id=tenant_id)
    runtime = {sid: {"events": [], "report": reports.get(UUID(sid)), "score_job": None,
                     "failed_score_job_id": None} for sid in session_ids}
    preferred_ids = {str(row["score_job_id"]) for row in participants if row.get("score_job_id")}
    # Keep timestamp ties for the legacy preferred-job fallback; the retry link
    # uses the separately defined (created_at, id) ordering.
    latest = select(JobRunModel.id, func.rank().over(
        partition_by=JobRunModel.target_id, order_by=JobRunModel.created_at.desc(),
    ).label("rank")).where(
        JobRunModel.tenant_id == tenant_id, JobRunModel.job_type == "score",
        JobRunModel.target_type == "session", JobRunModel.target_id.in_(session_ids),
    ).subquery()
    with get_session_for_tenant(tenant_id) as db:
        for sid, event_type, created_at in db.execute(select(
            EventLogModel.session_id, EventLogModel.event_type, func.min(EventLogModel.created_at),
        ).where(EventLogModel.tenant_id == tenant_id, EventLogModel.session_id.in_(session_ids))
            .group_by(EventLogModel.session_id, EventLogModel.event_type)):
            runtime[sid]["events"].append({"event_type": event_type, "created_at": created_at})
        jobs = [store.job_runs._serialize_row(row) for row in db.scalars(select(JobRunModel).where(
            JobRunModel.tenant_id == tenant_id,
            or_(JobRunModel.id.in_(preferred_ids),
                JobRunModel.id.in_(select(latest.c.id).where(latest.c.rank == 1))),
        ))]
    by_id = {job["id"]: job for job in jobs}
    jobs_by_session: dict[str, list[dict]] = {}
    for job in jobs:
        if job["target_type"] == "session" and job["job_type"] == "score":
            jobs_by_session.setdefault(job["target_id"], []).append(job)
    for participant in participants:
        sid = participant.get("session_id")
        if not sid:
            continue
        candidates = jobs_by_session.get(sid, [])
        runtime[sid]["score_job"] = by_id.get(participant.get("score_job_id")) or max(
            candidates, key=lambda job: str(job.get("created_at") or ""), default=None,
        )
        newest = max(candidates, key=lambda job: (str(job["created_at"]), job["id"]), default=None)
        if newest is not None and newest["status"] == "failed_permanent":
            runtime[sid]["failed_score_job_id"] = newest["id"]
    return runtime


def get_assessment_dashboard(*, run_id: UUID, tenant_id: str) -> AssessmentRunDashboard:
    run = AssessmentRun.model_validate(_get_run_payload(run_id, tenant_id=tenant_id))
    participant_payloads = sorted(
        _participant_payloads(run_id, tenant_id),
        key=lambda item: item["created_at"],
    )
    deliveries_by_participant_id = (
        list_assessment_email_deliveries_by_participant_ids(
            tenant_id=tenant_id,
            participant_ids={
                UUID(str(payload["id"]))
                for payload in participant_payloads
            },
        )
    )
    session_ids = {
        UUID(str(payload["session_id"]))
        for payload in participant_payloads
        if payload.get("session_id")
    }
    sessions_by_id = {
        session.id: session
        for session in session_repository.get_sessions(session_ids)
    }
    runtime = _dashboard_runtime(participant_payloads, tenant_id)
    participants = [
        _participant_with_runtime_fields(
            payload,
            tenant_id=tenant_id,
            runtime=runtime.get(str(payload.get("session_id"))),
            run_closed=run.status == "closed",
            session=(
                sessions_by_id.get(UUID(str(payload["session_id"])))
                if payload.get("session_id")
                else _SESSION_LOOKUP_UNSET
            ),
            email_deliveries_by_participant_id=(
                deliveries_by_participant_id
            ),
        )
        for payload in participant_payloads
    ]
    return AssessmentRunDashboard(
        run=run,
        summary=_dashboard_summary(participants),
        participants=participants,
    )


def retry_failed_assessment_score_jobs(
    *,
    run_id: UUID,
    tenant_id: str,
    request_id: str | None,
) -> AssessmentRunScoreRetryResponse:
    run_payload = _get_run_payload(run_id, tenant_id=tenant_id)
    if run_payload.get("status") == "closed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="run_closed",
        )

    launched_session_ids = [
        str(payload["session_id"])
        for payload in sorted(
            _participant_payloads(run_id, tenant_id),
            key=lambda item: item["created_at"],
        )
        if payload.get("session_id") and not payload.get("revoked_at")
    ]
    requeued: list[AssessmentRunScoreRetryItem] = []
    remaining_failed = 0
    for session_id in launched_session_ids:
        job = get_latest_job_for_target(
            tenant_id,
            target_type="session",
            target_id=session_id,
            job_type="score",
        )
        if job is None or job.status != "failed_permanent":
            continue
        try:
            updated = requeue_permanently_failed_job(
                job.job_id,
                tenant_id,
                request_id=request_id,
            )
        except (
            JobNotFailedPermanentError,
            ScoringInputUnavailableError,
        ):
            remaining_failed += 1
            continue
        if updated is not None:
            requeued.append(
                AssessmentRunScoreRetryItem(
                    session_id=session_id,
                    job_id=str(job.job_id),
                )
            )

    return AssessmentRunScoreRetryResponse(
        run_id=str(run_id),
        requeued=requeued,
        remaining_failed=remaining_failed,
    )


def _ensure_revoked_session_projection(db, participant_payload: dict[str, Any], *, tenant_id: str) -> bool:
    """Idempotently project a durable participant revocation onto its session, on db under its row lock.

    The review item writes through the store on its own connection, so it follows the revoke's commit.
    """
    changed = _void_revoked_session(db, participant_payload, tenant_id=tenant_id)
    if not participant_payload.get("session_id"):
        return changed
    session_id = UUID(str(participant_payload["session_id"]))
    revoked_at = _parse_datetime(participant_payload.get("revoked_at")) or _now()
    review_item = store.review_queue.get(session_id)
    if (
        review_item is not None
        and review_item.get("tenant_id") == tenant_id
        and review_item.get("status") == "open"
    ):
        store.review_queue[session_id] = {
            **review_item,
            "status": "voided",
            "resolution": "participant_revoked",
            "reviewer_note": participant_payload.get("revoke_reason"),
            "updated_at": revoked_at.isoformat(),
        }
        changed = True

    return changed


def _reconcile_revoked_participant_projection(
    participant_id: UUID,
    *,
    tenant_id: str,
    run_id: UUID,
) -> tuple[dict[str, Any], bool]:
    """Serialize projection healing on the session row, then the durable participant row."""
    with get_session_for_current_tenant() as db:
        row = lock_participant_session_first(db, participant_id, tenant_id=tenant_id, run_id=run_id)
        if row is None or row.revoked_at is None:
            raise RuntimeError("revoked_participant_projection_source_missing")
        payload = _participant_payload_from_row(row)
        changed = _ensure_revoked_session_projection(
            db,
            payload,
            tenant_id=tenant_id,
        )
        if (
            row.revoked_by_user_id == ASSESSMENT_AUTOREVOKE_ACTOR_ID
            and row.revoke_reason == ASSESSMENT_AUTOREVOKE_REASON
            and db.scalar(select(AuditLogModel.id).where(
                AuditLogModel.tenant_id == tenant_id,
                AuditLogModel.action == "revoke",
                AuditLogModel.resource_type == "assessment_participant",
                AuditLogModel.resource_id == str(participant_id),
            ).limit(1)) is None
        ):
            from app.repositories.audit import audit

            audit(
                UserContext(role="system", user_id=ASSESSMENT_AUTOREVOKE_ACTOR_ID,
                            organization_id=tenant_id, org_slug=""),
                "revoke", "assessment_participant", str(participant_id),
                {"run_id": str(run_id), "session_id": row.session_id,
                 "reason": row.revoke_reason, "revoked_by_user_id": row.revoked_by_user_id},
            )
            changed = True
        db.commit()
        return payload, changed


def revoke_assessment_participant(
    *,
    tenant_id: str,
    run_id: UUID,
    participant_id: UUID,
    revoked_by_user_id: str,
    reason: str,
    only_if_expired: bool = False,
) -> tuple[AssessmentParticipant, bool]:
    _get_run_payload(run_id, tenant_id=tenant_id)
    normalized_reason = reason.strip()
    if not normalized_reason:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Participant revoke reason is required",
        )
    if only_if_expired:
        from app.services.assessment_runs_records import _tenant_participant

        participant = _tenant_participant(participant_id, tenant_id=tenant_id)
        if participant and str(participant["run_id"]) == str(run_id):
            freeze_before_autorevoke(participant)
    now = _now()
    participant_changed = False
    with get_session_for_current_tenant() as db:
        row = lock_participant_session_first(db, participant_id, tenant_id=tenant_id, run_id=run_id)
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="assessment participant not found",
            )
        if row.revoked_at is None:
            if only_if_expired and not assessment_participant_expired(_participant_payload_from_row(row), now=now, include_void=True):
                return _participant_with_runtime_fields(_participant_payload_from_row(row), tenant_id=tenant_id), False
            session_id_value = row.session_id
            if session_id_value:
                session = session_repository.get_session(
                    UUID(session_id_value)
                )
                if session is None or session.tenant_id != tenant_id:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="assessment participant session is unavailable",
                    )
                from app.repositories.session_clock import timebox_paused
                from app.repositories.timebox_events import list_timebox_events

                # A pause that won the lock after the freeze check must survive for the next sweep.
                if only_if_expired and session.status != "void" and timebox_paused(list_timebox_events(session_id_value, db=db)):
                    return _participant_with_runtime_fields(_participant_payload_from_row(row), tenant_id=tenant_id), False
                # db holds the session row lock; the void writes on db.
                if only_if_expired and session.status != "void" and not transition_session_status(
                    db, session_id=session_id_value, tenant_id=tenant_id,
                    from_statuses=CANDIDATE_MUTABLE_SESSION_STATUSES, to_status="void", values={"updated_at": now},
                ).applied:
                    return _participant_with_runtime_fields(
                        _participant_payload_from_row(row), tenant_id=tenant_id,
                    ), False
            # Rotate to an undisclosed digest so no issued or in-flight invite
            # token can match after this terminal transition.
            row.launch_token_hash = _hash_token(_new_launch_token())
            row.revoked_at = now
            row.revoked_by_user_id = revoked_by_user_id
            row.revoke_reason = normalized_reason
            row.updated_at = now
            db.flush()
            # Item 32 (J6): the void commits with the revoke, so a submit waiting on the session row meets void (410).
            _void_revoked_session(db, _participant_payload_from_row(row), tenant_id=tenant_id)
            db.commit()
            participant_changed = True

    updated_payload, projection_changed = (
        _reconcile_revoked_participant_projection(
            participant_id,
            tenant_id=tenant_id,
            run_id=run_id,
        )
    )

    return _participant_with_runtime_fields(
        updated_payload,
        tenant_id=tenant_id,
    ), participant_changed or projection_changed


def _session_feedback_condition(session: Session) -> FeedbackCondition:
    value = (
        session.policy.get("feedback_condition")
        if isinstance(session.policy, dict)
        else None
    )
    # Sessions minted before the feedback-condition RCT ran the AI-feedback
    # journey, so runtime gates preserve that behavior when the key is absent.
    if value is None:
        return "ai_feedback"
    if value in _FEEDBACK_CONDITIONS:
        return value
    raise ValueError(f"unsupported feedback condition: {value}")


def _session_attempt_index(
    session: Session,
    participant_payload: dict[str, Any],
) -> int | None:
    value = session.policy.get("attempt_index")
    if value is None:
        value = participant_payload.get("attempt_index")
    return int(value) if value is not None else None


def _assigned_feedback_condition(
    *,
    participant_payload: dict[str, Any],
    run_payload: dict[str, Any] | None,
    run_policy: AssessmentRunPolicy,
    tenant_id: str,
) -> str:
    source_session_id = participant_payload.get("source_session_id")
    if source_session_id:
        source_session = session_repository.get_session(UUID(str(source_session_id)))
        if source_session is None or source_session.tenant_id != tenant_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Task 2 source session is unavailable for condition inheritance.",
            )
        return _session_feedback_condition(source_session)
    if run_policy.condition_assignment == "fixed" or run_payload is None:
        return run_policy.feedback_condition
    assignment = participant_payload.get("feedback_condition")
    if assignment not in _FEEDBACK_CONDITIONS:
        raise RuntimeError("randomized_feedback_condition_assignment_missing")
    return assignment


def _launch_assessment_session_for_participant(
    participant_payload: dict[str, Any],
    *,
    tenant_id: str,
    candidate_id: str,
    source_feedback_on_reaction_required: bool = False,
    require_active_organization: bool = False,
) -> tuple[AssessmentLaunchResponse, bool]:
    require_launch_accessible(participant_payload)
    is_preview = bool(participant_payload.get("is_preview"))
    run_payload: dict[str, Any] | None = None
    if is_preview:
        try:
            task_family_id = UUID(str(participant_payload["task_family_id"]))
        except (KeyError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Preview participant task family id is invalid.",
            ) from exc
        content = case_repository.get_family_content(task_family_id, tenant_id=tenant_id)
        task_family = content.family if content is not None else None
        case = content.case if content is not None else None
        if (
            task_family is None
            or case is None
            or case.tenant_id != tenant_id
            or task_family.status not in _PREVIEW_FAMILY_STATUSES
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Preview task family is no longer launchable.",
            )
    else:
        from app.services.assessment_attempt_family import run_content
        run_payload, content = run_content(participant_payload, tenant_id)
        task_family = content.family

    launch_expires_at = _parse_datetime(participant_payload.get("launch_expires_at"))
    if launch_expires_at is None or launch_expires_at <= _now():
        current_payload, _updated = _update_active_participant(
            UUID(str(participant_payload["id"])),
            tenant_id=tenant_id,
            expected_token_hash=str(participant_payload["launch_token_hash"]),
            updates={
                "launch_metadata": {
                    **(participant_payload.get("launch_metadata") or {}),
                    "expired_at": _now().isoformat(),
                },
                "updated_at": _now(),
            },
        )
        _raise_if_participant_revoked(current_payload)
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="assessment link expired",
        )

    # D103: both arms require reflection and reaction,
    # and bonus control requires the Task 1 score. Existing Task 2 stays reachable.
    if (
        not is_preview
        and not participant_payload.get("session_id")
        and participant_payload.get("attempt_role") == ASSESSMENT_ATTEMPT_ROLE_FINAL_MEMO
        and participant_payload.get("source_session_id")
    ):
        source_session_id = UUID(str(participant_payload["source_session_id"]))
        source_session = session_repository.get_session(source_session_id)
        if source_session is None or source_session.tenant_id != tenant_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Task 2 source session is unavailable.",
            )
        source_condition = _session_feedback_condition(source_session)
        source_event_types = {
            event.get("event_type")
            for event in session_repository.list_events(source_session_id)
        }
        gate_error = None
        if "self_reflection_submitted" not in source_event_types:
            gate_error = "self_reflection_required"
        elif "feedback_reaction_submitted" not in source_event_types:
            gate_error = "feedback_reaction_required"
        elif (
            source_condition == "self_reflection"
            and source_session.policy.get("improvement_bonus", False)
            and scoring_repository.get_report(source_session_id) is None
        ):
            gate_error = "score_pending"
        if gate_error:
            if source_feedback_on_reaction_required:
                return (
                    _source_feedback_launch(
                        participant_payload,
                        tenant_id=tenant_id,
                        candidate_id=candidate_id,
                    ),
                    False,
                )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=gate_error,
            )

    session_id_value = participant_payload.get("session_id")
    if session_id_value:
        session_id = UUID(str(session_id_value))
        session = session_repository.get_session(session_id)
        if (
            session is None
            or session.tenant_id != tenant_id
            or session.candidate_id != candidate_id
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="assessment session is unavailable for this participant",
            )
        seed_reentered_session(session, tenant_id=tenant_id)
        bootstrap = _session_bootstrap(
            session_id=session_id,
            candidate_id=candidate_id,
            tenant_id=tenant_id,
            task_family_id=session.task_family_id,
        )
        if (
            participant_payload.get("attempt_role")
            == ASSESSMENT_ATTEMPT_ROLE_FINAL_MEMO
            and participant_payload.get("submitted_at")
        ):
            start_url = f"/session/{session_id}/feedback"
        else:
            start_url = _session_start_url(session_id=session_id)
        current_payload, updated = _update_active_participant(
            UUID(str(participant_payload["id"])),
            tenant_id=tenant_id,
            expected_token_hash=str(participant_payload["launch_token_hash"]),
            expected_session_id=session_id,
            updates={
                "launch_metadata": {
                    **(participant_payload.get("launch_metadata") or {}),
                    "replay_attempted_at": _now().isoformat(),
                },
                "updated_at": _now(),
            },
        )
        if not updated:
            _raise_if_participant_revoked(current_payload)
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="assessment link not found",
            )
        return (
            AssessmentLaunchResponse(
                session_id=session_id,
                candidate_id=candidate_id,
                organization_id=tenant_id,
                participant_id=UUID(str(participant_payload["id"])),
                run_id=(
                    UUID(str(participant_payload["run_id"]))
                    if participant_payload.get("run_id")
                    else None
                ),
                is_preview=is_preview,
                session_start_url=start_url,
                session_bootstrap=bootstrap,
            ),
            False,
        )

    selected_attempts = (
        [task_family.flow_config.attempts[0].key]
        if is_preview
        else _run_attempt_keys(run_payload)
    )
    raw_attempt_index = participant_payload.get("attempt_index")
    attempt_index = int(raw_attempt_index) if raw_attempt_index is not None else 1
    try:
        attempt_key = selected_attempts[attempt_index - 1]
    except IndexError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Assessment participant attempt is outside the run protocol.",
        ) from exc

    require_launchable_family(task_family)
    run_policy = AssessmentRunPolicy.model_validate(
        (run_payload or {}).get("policy") or {}
    )
    try:
        instrument_snapshot = build_instrument_snapshot(
            task_family,
            content=content,
            tenant_id=tenant_id,
            attempt_key=attempt_key,
            assistant_mode="assessment_ai_assisted",
            session_policy={
                "demo_mode": "live",
                "oral_defense_required": run_policy.oral_defense_required,
            },
        )
        seed_plan = frozen_instrument_workspace_seed_plan(
            instrument_snapshot,
            tenant_id=tenant_id,
        )
        cowork_brief = compute_cowork_brief_from_snapshot(instrument_snapshot)
    except (
        CoworkBriefError,
        InstrumentSnapshotError,
        SourcePackWorkspaceSeedError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Assessment family cannot launch: {exc}",
        ) from exc

    if (
        run_payload is not None
        and run_policy.condition_assignment == "randomized"
        and not participant_payload.get("source_session_id")
    ):
        feedback_condition = _assign_randomized_feedback_condition(
            run_id=UUID(str(participant_payload["run_id"])),
            participant_id=UUID(str(participant_payload["id"])),
            tenant_id=tenant_id,
            two_tasks=len(selected_attempts) > 1,
        )
        participant_payload = {
            **participant_payload,
            "feedback_condition": feedback_condition,
        }
    feedback_condition = launch_feedback_condition(_assigned_feedback_condition(
        participant_payload=participant_payload,
        run_payload=run_payload,
        run_policy=run_policy,
        tenant_id=tenant_id,
    ), task_count=len(selected_attempts))

    duration_minutes = task_family.governance_policy.get("duration_minutes")
    if duration_minutes is not None and (
        not isinstance(duration_minutes, int) or duration_minutes < 1
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Assessment family governance duration is invalid.",
        )
    candidate_feedback_visibility = task_family.governance_policy.get(
        "candidate_feedback_visibility",
        "summary",
    )
    if candidate_feedback_visibility not in {"none", "summary", "full"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Assessment family candidate feedback visibility is invalid.",
        )

    now = _now()
    attempt_role = str(
        participant_payload.get("attempt_role")
        or ASSESSMENT_ATTEMPT_ROLE_SINGLE
    )
    inherited_preflight = _inherited_attempt_preflight(
        participant_payload,
        tenant_id=tenant_id,
        candidate_id=candidate_id,
        task_family_id=task_family.id,
    )
    frozen_attempt = instrument_snapshot["attempt"]
    improvement_bonus = run_policy.improvement_bonus
    if participant_payload.get("source_session_id"):
        source_session = session_repository.get_session(UUID(str(participant_payload["source_session_id"])))
        # Source existence and tenant ownership were checked during condition inheritance.
        improvement_bonus = bool(source_session.policy.get("improvement_bonus", False))
    session = Session(
        tenant_id=tenant_id,
        task_family_id=task_family.id,
        candidate_id=candidate_id,
        is_preview=is_preview,
        policy={
            "raw_content_opt_in": True,
            # Keep panel sessions aligned with the tenant policy's three-year default.
            "retention_ttl_days": 1095,
            "assistant_mode": "assessment_ai_assisted",
            "demo_mode": "live",
            "score_mode": "live",
            "assessment_mode": "assessment",
            "oral_defense_required": run_policy.oral_defense_required,
            "feedback_condition": feedback_condition,
            "improvement_bonus": improvement_bonus,
            "panel_study": bool((run_payload or {}).get("panel_study")),
            "is_preview": is_preview,
            "workspace_runtime": "candidate_workspace",
            "direct_edit_capability_version": "1.0",
            "dictation_mode": "internal_test" if is_preview else "participant",
            "cowork_brief": cowork_brief,
            "preflight_inherited_from_attempt_1": bool(inherited_preflight),
            "candidate_feedback_visibility": candidate_feedback_visibility,
            # COPY? Provisional candidate-facing feedback timing detail.
            "candidate_feedback_visibility_detail": (
                "Private developmental feedback is available after scoring; "
                "staff can access the internal report."
            ),
            "assessment_run_id": participant_payload.get("run_id"),
            "assessment_participant_id": participant_payload["id"],
            "participant_email": participant_payload["participant_email"],
            "attempt_key": attempt_key,
            "attempt_group_id": participant_payload.get("attempt_group_id"),
            "attempt_index": participant_payload.get("attempt_index"),
            "attempt_role": attempt_role,
            "source_session_id": participant_payload.get("source_session_id"),
            "source_pack_variant": frozen_attempt["pack_variant"],
            "evidence_only_submission": False,
            "final_memo_required": True,
            "time_limit_minutes": duration_minutes,
        },
        instrument_snapshot=instrument_snapshot,
        simulation_spec_id=str(instrument_snapshot["simulation_spec"]["id"]),
        simulation_spec_version=str(
            instrument_snapshot["simulation_spec"]["version"]
        ),
        created_at=now,
        updated_at=now,
    )
    insert_launch_session(session)
    if inherited_preflight:
        session_repository.append_events(
            session.id,
            [
                {
                    "event_type": "candidate_preflight_acknowledged",
                    "payload": {
                        "source_session_id": str(inherited_preflight),
                    },
                },
                {
                    "event_type": "preflight_completed",
                    "payload": {"source": "attempt_1_inheritance"},
                },
                {
                    "event_type": "session_started",
                    "payload": {"source": "attempt_1_inheritance"},
                },
            ],
            producer="session_lifecycle",
        )
    try:
        seed_generated_source_pack_workspace(str(session.id), seed_plan)
    except SourcePackWorkspaceSeedError as exc:
        _void_unclaimed_launch_session(session.id, tenant_id=tenant_id)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Assessment workspace seed failed: {exc}",
        ) from exc

    try:
        current_payload, launched = _update_active_participant(
            UUID(str(participant_payload["id"])),
            tenant_id=tenant_id,
            expected_token_hash=str(participant_payload["launch_token_hash"]),
            expected_session_id=None,
            active_run_id=(
                UUID(str(participant_payload["run_id"]))
                if participant_payload.get("run_id")
                else None
            ),
            updates={
                "session_id": str(session.id),
                "source_pack_variant": str(frozen_attempt["pack_variant"]),
                "launch_metadata": {
                    **(participant_payload.get("launch_metadata") or {}),
                    "candidate_id": candidate_id,
                    "private_debrief_path": _private_debrief_path(session.id),
                },
                "launched_at": now,
                "updated_at": now,
            },
            require_active_organization=require_active_organization,
        )
    except _AssessmentRunClosedDuringMutationError as exc:
        _void_unclaimed_launch_session(session.id, tenant_id=tenant_id)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="assessment run is closed",
        ) from exc
    except _OrganizationInactiveDuringMutationError as exc:
        from app.services.org_portal import inactive_organization_error

        _void_unclaimed_launch_session(session.id, tenant_id=tenant_id)
        raise inactive_organization_error(exc.status_value, status.HTTP_409_CONFLICT) from exc
    if not launched:
        _void_unclaimed_launch_session(session.id, tenant_id=tenant_id)
        _raise_if_participant_revoked(current_payload)
        if current_payload is not None and current_payload.get("session_id"):
            return _launch_assessment_session_for_participant(
                current_payload,
                tenant_id=tenant_id,
                candidate_id=candidate_id,
            )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="assessment link not found",
        )

    bootstrap = _session_bootstrap(
        session_id=session.id,
        candidate_id=candidate_id,
        tenant_id=tenant_id,
        task_family_id=task_family.id,
    )
    start_url = _session_start_url(session_id=session.id)
    return (
        AssessmentLaunchResponse(
            session_id=session.id,
            candidate_id=candidate_id,
            organization_id=tenant_id,
            participant_id=UUID(str(participant_payload["id"])),
            run_id=(
                UUID(str(participant_payload["run_id"]))
                if participant_payload.get("run_id")
                else None
            ),
            is_preview=is_preview,
            session_start_url=start_url,
            session_bootstrap=bootstrap,
        ),
        True,
    )


def _strip_assessment_task_suffix(label: str) -> str:
    return re.sub(r"\s+(?:Task|Attempt) \d+\Z", "", label).strip()


def _maybe_enqueue_score_heal(
    *,
    session: Any,
    session_id: UUID,
    tenant_id: str,
    candidate_id: str,
) -> None:
    """Recover a submitted session whose scoring enqueue was lost.

    Submit normally creates the score job itself. The heal protects against an
    interrupted or otherwise missing enqueue without re-running scoring: any
    existing score job for the session (in-flight OR failed_permanent) blocks
    it, and the age gate keeps it out of the submit request's window. The 409
    response is unchanged either way.
    """
    if session.status != "submitted":
        return
    if _latest_score_job_for_session(session_id=session_id, tenant_id=tenant_id) is not None:
        return
    events = session_repository.list_events(session_id)
    submitted_at = _first_event_timestamp(events, "session_submitted") or _parse_datetime(
        getattr(session, "updated_at", None)
    )
    if submitted_at is None:
        return
    if (_now() - submitted_at).total_seconds() < ASSESSMENT_SCORE_HEAL_MIN_SUBMITTED_AGE_SECONDS:
        return
    from app.services.oral_responses import oral_requirements_error

    oral_error = oral_requirements_error(session)
    if oral_error is not None:
        logger.warning(
            "assessment_score_heal_blocked session_id=%s tenant_id=%s reason=%s",
            session_id,
            tenant_id,
            oral_error,
        )
        return
    from app.services.score_submission import frozen_live_score_template_id
    from app.services.session_finalization import finalize_submission

    # Repair mode: the job and the participant mirror commit together; publication and this log follow.
    repaired = finalize_submission(session, events=[], submit=None)
    if repaired.transition.status == "void":
        # A revoke won the session lock: answer what a fresh request answers (410).
        require_candidate_session_accessible(session_repository.get_session(session_id))
    accepted = repaired.score_job
    if accepted is None:
        return
    template_id = frozen_live_score_template_id(session)
    logger.warning(
        "assessment_score_heal_enqueued session_id=%s tenant_id=%s job_id=%s template_id=%s",
        session_id,
        tenant_id,
        accepted.job_id,
        template_id,
    )


def _steps_prior_record(session: Session) -> StepsSessionRecord | None:
    from app.services.score_job_inputs import _adaptive_source_session

    if not session.policy.get("source_session_id"):
        return None
    source = _adaptive_source_session(session)
    if source.candidate_id != session.candidate_id:
        raise ValueError("moves_prior_candidate_mismatch")
    # Chart scores need the served run receipt, not retained participant text.
    receipt = next((event["payload"] for event in session_repository.list_events(source.id)
                    if event["event_type"] == "feedback_instance_served"), None)
    prior = None
    if receipt is not None and receipt.get("score_run_id") is not None:
        prior = scoring_repository.get_score_for_run(source.id, receipt["score_run_id"])
    elif receipt is None and _session_feedback_condition(session) == "self_reflection":
        prior = scoring_repository.get_score(source.id)
    return prior.session_record if prior is not None else None


def get_assessment_debrief(*, session_id: UUID, tenant_id: str, candidate_id: str) -> AssessmentDebrief:
    participant_payload = _find_participant_by_session(session_id, tenant_id=tenant_id)
    session = session_repository.get_session(session_id)
    if session is None or session.tenant_id != tenant_id or session.candidate_id != candidate_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="assessment session not found")
    refuse_retired_session(session)
    feedback_condition = _session_feedback_condition(session)
    if (
        feedback_condition == "self_reflection"
        and _session_attempt_index(session, participant_payload) == 1
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="feedback_withheld",
        )
    report = scoring_repository.get_report(session_id)
    served = first_served_feedback(tenant_id=tenant_id, session_id=session_id) if report is not None else None
    if not score_publication(score_available=report is not None, served=served is not None).candidate_ready:
        if report is None:
            _maybe_enqueue_score_heal(
                session=session,
                session_id=session_id,
                tenant_id=tenant_id,
                candidate_id=candidate_id,
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            # COPY? Provisional candidate-facing pending state.
            detail="Assessment feedback is not ready yet.",
        )
    assert report is not None and served is not None  # candidate_ready with feedback required

    score = report.score_result

    now = _now()
    events = session_repository.list_events(session_id)
    if _self_assessment_status(
        participant_payload=participant_payload, session=session, events=events,
    ).required:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="self_assessment_required")
    score_job = _latest_score_job_for_session(
        session_id=session_id,
        tenant_id=tenant_id,
        preferred_job_id=participant_payload.get("score_job_id"),
    )
    submitted_at = participant_payload.get("submitted_at")
    if submitted_at is None:
        submitted_at = _timestamp_payload_value(_first_event_timestamp(events, "session_submitted"))
    score_job_id = (
        str(score_job["id"])
        if score_job is not None and score_job.get("id")
        else participant_payload.get("score_job_id")
    )
    updated_payload, updated = _update_active_participant(
        UUID(participant_payload["id"]),
        tenant_id=tenant_id,
        expected_session_id=session_id,
        updates={
            "submitted_at": submitted_at,
            "score_job_id": score_job_id,
            "scored_at": score.scored_at,
            "debrief_viewed_at": now,
            "updated_at": now,
        },
    )
    if not updated:
        _raise_if_participant_revoked(updated_payload)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="assessment participant state changed before debrief",
        )
    assert updated_payload is not None
    if updated_payload.get("is_preview"):
        next_attempt_start_url, next_attempt_label, next_attempt_session_id = None, None, None
    else:
        next_attempt_start_url, next_attempt_label, next_attempt_session_id = (
            _ensure_next_assessment_attempt(
                updated_payload,
                session_id=session_id,
                tenant_id=tenant_id,
            )
        )
    attempt_role = str(updated_payload.get("attempt_role") or ASSESSMENT_ATTEMPT_ROLE_SINGLE)
    source_session_id = (
        UUID(str(updated_payload["source_session_id"])) if updated_payload.get("source_session_id") else None
    )
    participant_label = _strip_assessment_task_suffix(
        str(updated_payload.get("participant_label") or "").strip()
    ) or None
    # Completion waits for a scored session and its usefulness reaction.
    feedback_reaction_recorded = any(
        event.get("event_type") == "feedback_reaction_submitted"
        for event in events
    )
    if feedback_reaction_recorded:
        launch_metadata = updated_payload.get("launch_metadata")
        external_ref = (
            launch_metadata.get("external_ref")
            if isinstance(launch_metadata, dict)
            else None
        )
        completion_code, completion_redirect_url = panel_completion_for_session(
            session_id=session_id,
            task_count=len(session.instrument_snapshot["flow_config"]["attempts"]),
            policy=session.policy,
            run_id=participant_payload.get("run_id"),
            attempt_role=attempt_role,
            external_ref=external_ref,
            tenant_id=tenant_id,
        )
    else:
        completion_code, completion_redirect_url = None, None
    reflection_event = next((event for event in events if event.get("event_type") == "self_reflection_submitted"), None)
    from app.services.feedback_chat import availability
    debrief = AssessmentDebrief(
        feedback_chat=availability(session),
        session_id=session_id,
        overall_score=score.overall_score,
        adaptive_feedback_pair=score.adaptive_feedback_pair,
        run_id=(
            UUID(str(participant_payload["run_id"]))
            if participant_payload.get("run_id")
            else None
        ),
        participant_id=UUID(participant_payload["id"]),
        participant_email=participant_payload["participant_email"],
        participant_label=participant_label,
        attempt_group_id=UUID(str(updated_payload["attempt_group_id"])) if updated_payload.get("attempt_group_id") else None,
        attempt_index=int(updated_payload["attempt_index"]) if updated_payload.get("attempt_index") is not None else None,
        attempt_role=attempt_role,
        feedback_condition=feedback_condition,
        source_session_id=source_session_id,
        source_pack_variant=str(updated_payload["source_pack_variant"]) if updated_payload.get("source_pack_variant") else None,
        next_attempt_start_url=next_attempt_start_url,
        next_attempt_label=next_attempt_label,
        next_attempt_session_id=next_attempt_session_id,
        summary_strip=served[1]["debrief"]["summary_strip"],
        fluency_sections=served[1]["debrief"]["fluency_sections"],
        internal_report_path=None,
        completion_code=completion_code,
        completion_redirect_url=completion_redirect_url,
        feedback_reaction_recorded=feedback_reaction_recorded,
        improvement_bonus=bool(session.policy.get("improvement_bonus", False)),
        self_reflection_recorded=reflection_event is not None,
        self_reflection_dimensions=_self_reflection_dimensions(),
        self_reflection=(
            _reflection_answers(reflection_event["payload"])
            if reflection_event is not None else None
        ),
    )

    debrief.feedback_instance_id = UUID(served[0]["instance_id"])
    return AssessmentDebrief.model_validate({**debrief.model_dump(), **served[1]["debrief"]})


def _self_assessment_attempt_index(session: Session, participant_payload: dict[str, Any]) -> int | None:
    attempt_index = _session_attempt_index(session, participant_payload)
    # Single-task runs and previews store no attempt index; their only task is Task 1.
    if attempt_index is None and participant_payload.get("attempt_role") == ASSESSMENT_ATTEMPT_ROLE_SINGLE:
        return 1
    return attempt_index if attempt_index in {1, 2} else None


def _self_assessment_status(
    *, participant_payload: dict[str, Any], session: Session, events: list[dict[str, Any]],
) -> SelfAssessmentStatus:
    recorded_event = next(
        (event for event in events if event.get("event_type") == "self_assessment_submitted"), None,
    )
    attempt_index = _self_assessment_attempt_index(session, participant_payload)
    opened = bool(participant_payload.get("debrief_viewed_at")) or (
        _session_feedback_condition(session) == "self_reflection"
        and attempt_index == 1
        and any(event.get("event_type") == "self_reflection_submitted" for event in events)
    )
    return SelfAssessmentStatus(
        session_id=session.id,
        # Zero marks an unresolved legacy attempt without adding a rating gate.
        attempt_index=attempt_index if attempt_index is not None else 0,
        required=attempt_index is not None and recorded_event is None and not opened,
        recorded=SelfAssessmentRecord(
            **recorded_event["payload"], recorded_at=_event_timestamp(recorded_event),
        ) if recorded_event is not None else None,
    )


def _self_assessment_context(
    *, session_id: UUID, tenant_id: str, candidate_id: str,
) -> tuple[dict[str, Any], Session, list[dict[str, Any]]]:
    # Keep the reflection's access checks without its Task 1 restriction or score-job healing.
    participant_payload = _find_participant_by_session(session_id, tenant_id=tenant_id)
    session = session_repository.get_session(session_id)
    if session is None or session.tenant_id != tenant_id or session.candidate_id != candidate_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="assessment session not found")
    if _self_assessment_attempt_index(session, participant_payload) is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="self_assessment_not_applicable")
    require_candidate_session_accessible(session)
    if session.status not in {"submitted", "scored"}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="session_not_submitted")
    refuse_retired_session(session)
    return participant_payload, session, session_repository.list_events(session_id)


def get_self_assessment_status(
    *, session_id: UUID, tenant_id: str, candidate_id: str,
) -> SelfAssessmentStatus:
    participant_payload, session, events = _self_assessment_context(
        session_id=session_id, tenant_id=tenant_id, candidate_id=candidate_id,
    )
    return _self_assessment_status(participant_payload=participant_payload, session=session, events=events)


def record_self_assessment(
    *, session_id: UUID, tenant_id: str, candidate_id: str, rating: int, comment: str | None,
) -> SelfAssessmentStatus:
    participant_payload, session, events = _self_assessment_context(
        session_id=session_id, tenant_id=tenant_id, candidate_id=candidate_id,
    )
    current = _self_assessment_status(participant_payload=participant_payload, session=session, events=events)
    if current.recorded is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="self_assessment_already_recorded")
    if not current.required:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="self_assessment_closed")
    inserted = session_repository.append_events(
        session_id,
        [{"event_type": "self_assessment_submitted", "payload": {"rating": rating, "comment": comment}}],
        producer="session_ingest",
        unique_event_types=frozenset({"self_assessment_submitted"}),
    )
    if inserted == 0:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="self_assessment_already_recorded")
    return _self_assessment_status(
        participant_payload=participant_payload, session=session, events=session_repository.list_events(session_id),
    )


def _self_reflection_context(
    *,
    session_id: UUID,
    tenant_id: str,
    candidate_id: str,
) -> tuple[dict[str, Any], Session, list[dict[str, Any]]]:
    participant_payload = _find_participant_by_session(
        session_id, tenant_id=tenant_id
    )
    session = session_repository.get_session(session_id)
    if (
        session is None
        or session.tenant_id != tenant_id
        or session.candidate_id != candidate_id
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="assessment session not found",
        )
    attempt_index = _session_attempt_index(session, participant_payload)
    if attempt_index != 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="self_reflection_not_applicable",
        )
    require_candidate_session_accessible(session)
    if session.status not in {"submitted", "scored"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="session_not_submitted",
        )
    refuse_retired_session(session)
    _maybe_enqueue_score_heal(
        session=session,
        session_id=session_id,
        tenant_id=tenant_id,
        candidate_id=candidate_id,
    )
    participant_payload = _find_participant_by_session(
        session_id,
        tenant_id=tenant_id,
    )
    return participant_payload, session, session_repository.list_events(session_id)


def _self_reflection_dimensions() -> list[SelfReflectionDimension]:
    dimensions_by_key = {dimension.key: dimension for dimension in FLUENCY_DIMENSIONS}
    return [
        SelfReflectionDimension(
            key=key,
            label=dimensions_by_key[key].label,
            subtitle=dimensions_by_key[key].subtitle,
            definition=dimensions_by_key[key].definition,
        )
        for key in REFLECTION_DIMENSION_KEYS
    ]


def _self_reflection_status(
    *,
    session_id: UUID,
    participant_payload: dict[str, Any],
    session: Session,
    events: list[dict[str, Any]],
) -> SelfReflectionStatus:
    recorded_event = next(
        (
            event
            for event in events
            if event.get("event_type") == "self_reflection_submitted"
        ),
        None,
    )
    if participant_payload.get("is_preview"):
        next_attempt_start_url, next_attempt_label, next_attempt_session_id = None, None, None
    else:
        next_attempt_start_url, next_attempt_label, next_attempt_session_id = _ensure_next_assessment_attempt(
            participant_payload,
            session_id=session_id,
            tenant_id=session.tenant_id,
        )
    improvement_bonus = bool(session.policy.get("improvement_bonus", False))
    report = scoring_repository.get_report(session_id)
    score_job = _latest_score_job_for_session(
        session_id=session_id, tenant_id=session.tenant_id,
        preferred_job_id=participant_payload.get("score_job_id"),
    )
    publication = session_score_publication(
        session, score_available=report is not None, feedback_condition=_session_feedback_condition(session),
        attempt_index=1,
        job_status=score_job.get("status") if score_job is not None else None,
    )
    score_failed = not publication.candidate_ready and publication.job == "failed"
    self_assessment = _self_assessment_status(participant_payload=participant_payload, session=session, events=events)
    status_ = SelfReflectionStatus(
        self_assessment=self_assessment,
        session_id=session_id,
        attempt_index=1,
        feedback_condition=_session_feedback_condition(session),
        improvement_bonus=improvement_bonus,
        overall_score_out_of_5=None,
        score_state="ready" if publication.candidate_ready else "failed" if score_failed else "pending",
        score_stage=(
            score_job_stage(
                job_type=score_job.get("job_type"),
                status=score_job.get("status"),
                result_payload=score_job.get("result_payload"),
            )
            if report is None and score_job is not None
            else None
        ),
        score_error_detail=job_error_fields(score_job)[1] if score_failed else None,
        recorded=recorded_event is not None,
        recorded_at=(
            _event_timestamp(recorded_event)
            if recorded_event is not None
            else None
        ),
        reflection=(
            _reflection_answers(recorded_event["payload"])
            if recorded_event is not None else None
        ),
        feedback_reaction_recorded=any(
            event.get("event_type") == "feedback_reaction_submitted" for event in events
        ),
        dimensions=_self_reflection_dimensions(),
        next_attempt_start_url=next_attempt_start_url,
        next_attempt_label=next_attempt_label,
        next_attempt_session_id=next_attempt_session_id,
    )
    if frozen_scoring_protocol((session.instrument_snapshot or {}).get("flow_config")) != "steps_v1":
        return status_
    return status_.model_copy(update=steps_reflection_fields(
        session, report, improvement_bonus=improvement_bonus, required=self_assessment.required))


def get_self_reflection_status(
    *,
    session_id: UUID,
    tenant_id: str,
    candidate_id: str,
) -> SelfReflectionStatus:
    participant_payload, session, events = _self_reflection_context(
        session_id=session_id,
        tenant_id=tenant_id,
        candidate_id=candidate_id,
    )
    return _self_reflection_status(
        session_id=session_id,
        participant_payload=participant_payload,
        session=session,
        events=events,
    )


def record_self_reflection(
    *,
    session_id: UUID,
    tenant_id: str,
    candidate_id: str,
    did_well: str,
    improve_next: str,
) -> SelfReflectionStatus:
    participant_payload, session, events = _self_reflection_context(
        session_id=session_id,
        tenant_id=tenant_id,
        candidate_id=candidate_id,
    )
    if _self_assessment_status(
        participant_payload=participant_payload, session=session, events=events,
    ).required:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="self_assessment_required")
    if any(
        event.get("event_type") == "self_reflection_submitted"
        for event in events
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="self_reflection_already_recorded",
        )
    inserted = session_repository.append_events(
        session_id,
        [
            {
                "event_type": "self_reflection_submitted",
                "payload": {
                    "attempt_index": 1,
                    "did_well": did_well,
                    "improve_next": improve_next,
                },
            }
        ],
        producer="session_ingest",
        unique_event_types=frozenset({"self_reflection_submitted"}),
    )
    if inserted == 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="self_reflection_already_recorded",
        )
    return _self_reflection_status(
        session_id=session_id,
        participant_payload=participant_payload,
        session=session,
        events=session_repository.list_events(session_id),
    )


def record_feedback_reaction(
    *,
    session_id: UUID,
    tenant_id: str,
    candidate_id: str,
    usefulness: str,
) -> None:
    """Persist the single post-feedback reaction; it is not scoring evidence (WS19 P-3, D88)."""
    # Same 404 oracle as the debrief read: the session must belong to an
    # assessment participant in this tenant and to this candidate.
    _find_participant_by_session(
        session_id, tenant_id=tenant_id
    )
    session = session_repository.get_session(session_id)
    if (
        session is None
        or session.tenant_id != tenant_id
        or session.candidate_id != candidate_id
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="assessment session not found",
        )
    require_candidate_session_accessible(session)
    refuse_retired_session(session)
    # The scored report must be ready.
    if (
        session.status not in {"submitted", "scored"}
        or scoring_repository.get_report(session_id) is None
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="feedback_reaction_not_available",
        )
    payload: dict[str, Any] = {"usefulness": usefulness}
    from app.services.feedback_chat import close_chat

    # First reaction wins under the session lock.
    inserted = session_repository.append_events(
        session_id,
        [{"event_type": "feedback_reaction_submitted", "payload": payload}],
        producer="session_ingest",
        unique_event_types=frozenset({"feedback_reaction_submitted"}),
        on_insert=(lambda db: close_chat(session_id, db=db, tenant_id=tenant_id))
        if session.policy.get('attempt_role') == 'single' else None,
    )
    if inserted == 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="feedback_reaction_already_recorded",
        )
