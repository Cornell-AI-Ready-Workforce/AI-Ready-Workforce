from dataclasses import dataclass
from typing import Annotated
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from app.api.v1.endpoints import feedback_chat
from app.api.post_submit_poll import poll_not_modified, read_poll_version, set_poll_etag
from app.api.v1.endpoints.session_access import _get_session_for_tenant, get_session_access_for_user
from app.api.v1.endpoints.session_html_work_surface import html_work_surface_from_case

from app.core.candidate_session import (
    CANDIDATE_MUTABLE_SESSION_STATUSES,
    CANDIDATE_SESSION_MUTATION_CLOSED_DETAIL,
)
from app.services.candidate_session_access import (
    require_candidate_session_accessible,
    require_candidate_session_mutable,
)
from app.api.deps import (
    require_roles,
)
from app.core.config import get_settings
from app.core.security import UserContext
from app.schemas.jobs import (
    CandidateJobStatus,
    JobStatus,
)
from app.schemas.sessions import (
    CandidateScoringPreflightResponse,
    EventIngestResponse,
    SessionEvent,
    SessionEventListResponse,
    EventsIngestRequest,
    Session,
    SessionCreate,
    SessionDetail,
    SessionModeRequest,
    SessionSubmitResponse,
    SessionSubmitRequest,
)
from app.schemas.cases import (
    CaseSpec,
)
from app.schemas.contracts import FeedbackInstanceDisplayedRequest
from app.services.feedback_instances import record_feedback_instance_displayed
from app.services.admin_policy import get_policy
from app.services.jobs import (
    candidate_job_status,
    get_latest_job_for_target,
)
from app.services.score_submission import get_submit_owned_live_score_job
from app.services.session_finalization import finalize_submission, repair_repeat_submit, require_submit_access
from app.events import content_reference
from app.services.analytics_events import emit_session_submitted
from app.repositories.audit import audit
from app.services.deliverable_utils import get_deliverable, render_deliverable_submission_text
from app.services.memory import session_digest_service
from app.services.oral_responses import oral_requirements_error, session_allows_fixture_oral_seed
from app.services.raw_content_retention import (
    redact_evaluator_only_payload_keys,
    sanitize_event_payload_for_raw_content_policy,
)
from app.services.assessment_preflight import (
    has_candidate_preflight_acknowledgement,
    is_assessment_session,
    require_assessment_preflight_acknowledgement,
    require_assessment_preflight_for_events,
)
from app.services.assessment_launch_insert import insert_launch_session
from app.services.defense_session import build_defense_session
from app.services.assessment_runs import (
    assessment_event_coverage,
    assessment_expected_event_groups,
)
from app.services.assessment_runs_attempts import (
    next_assessment_attempt_session_id,
)
from app.services.candidate_scoring_preflight import (
    CANDIDATE_SCORING_WORKER_READY_DETAIL,
    require_candidate_scoring_worker_ready,
)
from app.repositories.session_clock import (
    mutation_refusal,
    PAUSED_DETAIL,
    SUBMIT_PAUSED_DETAIL,
    record_cowork_tour_termination,
)
from app.api.workspace_access import visible_timebox_fields
from app.services.candidate_session_access import refuse_paused_append
from app.events.timebox import PAUSE_EVENTS
from app.services.session_timebox import (
    freeze_expired_session_if_due,
    should_defer_timebox_until_tour,
)
from app.repositories.runtime import case_repository, session_repository
from app.repositories.session_reads import get_session_scenario_slug
from app.services.case_blueprints import hydrate_case_blueprint
from app.services.cowork_brief import (
    cowork_selection_stream_position,
    CoworkBriefError,
    CoworkSubmissionGateError,
    compute_cowork_brief_from_snapshot,
    render_cowork_submission,
    select_cowork_submission_deliverables,
)
from app.services.cowork_session import is_cowork_workspace_session
from app.services.workspace_dictation import effective_workspace_dictation_mode
from app.services.instrument_snapshot import (
    InstrumentSnapshotError,
    build_instrument_snapshot,
    require_instrument_snapshot,
)
from app.services.source_pack_workspace import (
    SourcePackWorkspaceSeedError,
    frozen_instrument_workspace_seed_plan,
    seed_generated_source_pack_workspace,
)

router = APIRouter(prefix="/v1/sessions", tags=["sessions"])
router.include_router(feedback_chat.router)


@dataclass(frozen=True)
class SubmissionRequirements:
    primary_deliverable_type: str | None = None
    async_oral_defense_required: bool = False


SLIDE_PRIMARY_DELIVERABLE_TYPES = {"slides", "slides_file"}


def _submission_requirements_for_case(
    case: CaseSpec,
    policy: dict,
) -> SubmissionRequirements:
    primary_deliverable_type = None
    policy_primary = policy.get("primary_deliverable_type")
    if isinstance(policy_primary, str) and policy_primary.strip():
        primary_deliverable_type = policy_primary.strip()

    policy_async = policy.get("async_oral_defense_required")
    async_oral_defense_required = policy_async if isinstance(policy_async, bool) else False

    if case is not None:
        summary = hydrate_case_blueprint(case).blueprint_summary
        deliverable_types = set(summary.deliverable_types)
        workspace_modes = set(summary.workspace_modes)
        if primary_deliverable_type is None and "slides" in deliverable_types:
            primary_deliverable_type = "slides"
        if not isinstance(policy_async, bool) and "slides" in deliverable_types and "oral" in workspace_modes:
            async_oral_defense_required = True

    return SubmissionRequirements(
        primary_deliverable_type=primary_deliverable_type,
        async_oral_defense_required=async_oral_defense_required,
    )


def _submission_requirements_for_session(session: Session) -> SubmissionRequirements:
    policy = session.policy if isinstance(session.policy, dict) else {}
    primary = policy.get("primary_deliverable_type")
    return SubmissionRequirements(
        primary_deliverable_type=(
            primary.strip()
            if isinstance(primary, str) and primary.strip()
            else None
        ),
        async_oral_defense_required=bool(
            policy.get("async_oral_defense_required", False)
        ),
    )


def _primary_deliverable_type_matches(required_type: str | None, deliverable: dict) -> bool:
    if required_type is None:
        return True
    actual_type = str(deliverable.get("deliverable_type") or "").strip()
    if required_type == "slides":
        return actual_type in SLIDE_PRIMARY_DELIVERABLE_TYPES
    return actual_type == required_type


def _raw_content_opted_in(policy: dict) -> bool:
    return bool(policy.get("raw_content_opt_in", False))


def _redact_session_raw_content(session: Session) -> Session:
    if _raw_content_opted_in(session.policy) or not session.final_response:
        return session
    payload = session.model_dump(mode="json")
    payload["final_response"] = None
    return Session.model_validate(payload)


@router.post("", response_model=Session, status_code=status.HTTP_201_CREATED)
def create_session(
    payload: SessionCreate,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "developer")),
) -> Session:
    content = case_repository.get_family_content(payload.task_family_id, tenant_id=user.tenant_id)
    if content is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task family not found")
    task_family = content.family
    if task_family.status != "published":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Task family must be published before a candidate session can start",
        )

    tenant_policy = get_policy(user.tenant_id)
    resolved_policy = dict(payload.policy)
    resolved_policy.setdefault("raw_content_opt_in", tenant_policy.raw_content_default_opt_in)
    resolved_policy.setdefault("retention_ttl_days", tenant_policy.default_retention_ttl_days)
    resolved_policy.setdefault("assistant_mode", "assessment")
    if is_cowork_workspace_session(resolved_policy):
        resolved_policy["direct_edit_capability_version"] = "1.0"
    diagnostics = task_family.generation_diagnostics if task_family is not None else {}
    template_id = diagnostics.get("template_id") if isinstance(diagnostics, dict) else None
    if isinstance(template_id, str) and template_id.strip():
        resolved_policy.setdefault("demo_template_id", template_id.strip())
    requirements = _submission_requirements_for_case(content.case, resolved_policy)
    if requirements.primary_deliverable_type:
        resolved_policy.setdefault("primary_deliverable_type", requirements.primary_deliverable_type)
    if requirements.async_oral_defense_required:
        resolved_policy.setdefault("async_oral_defense_required", True)
        resolved_policy.setdefault("oral_defense_required", False)

    raw_attempt_index = resolved_policy.get("attempt_index")
    try:
        attempt_index = (
            int(raw_attempt_index)
            if raw_attempt_index is not None
            else None
        )
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="flow_config_attempt_index_invalid",
        ) from exc
    try:
        instrument_snapshot = build_instrument_snapshot(
            task_family,
            content=content,
            tenant_id=user.tenant_id,
            attempt_key=payload.attempt_key,
            attempt_index=attempt_index,
            task_variant_id=payload.task_variant_id,
            assistant_mode=str(
                resolved_policy.get("assistant_mode", "assessment")
            ),
            assessment_template_id=(
                resolved_policy["demo_template_id"].strip()
                if isinstance(resolved_policy.get("demo_template_id"), str)
                and resolved_policy["demo_template_id"].strip()
                else None
            ),
            session_policy=resolved_policy,
        )
    except InstrumentSnapshotError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    source_pack_seed_plan = None
    if is_cowork_workspace_session(resolved_policy):
        try:
            source_pack_seed_plan = frozen_instrument_workspace_seed_plan(
                instrument_snapshot,
                tenant_id=user.tenant_id,
            )
        except SourcePackWorkspaceSeedError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        # Freeze the structured cowork brief fields into policy at creation (WS10 B1, D26).
        try:
            resolved_policy["cowork_brief"] = compute_cowork_brief_from_snapshot(
                instrument_snapshot
            )
        except CoworkBriefError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    ttl = int(resolved_policy["retention_ttl_days"])
    if ttl <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="retention_ttl_days must be > 0")
    if ttl > tenant_policy.max_retention_ttl_days:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"retention_ttl_days cannot exceed {tenant_policy.max_retention_ttl_days}",
        )

    session = Session(
        tenant_id=user.tenant_id,
        task_family_id=payload.task_family_id,
        candidate_id=payload.candidate_id,
        policy=resolved_policy,
        instrument_snapshot=instrument_snapshot,
        tool_version_at_decision=get_settings().api_version,
        simulation_spec_id=str(
            instrument_snapshot["simulation_spec"]["id"]
        ),
        simulation_spec_version=str(
            instrument_snapshot["simulation_spec"]["version"]
        ),
    )
    insert_launch_session(session)
    if source_pack_seed_plan is not None:
        seed_generated_source_pack_workspace(str(session.id), source_pack_seed_plan)
    audit(user, "create", "session", str(session.id), {"candidate_id": payload.candidate_id})
    return session


@router.get("", response_model=dict[str, list[Session]])
def list_sessions(
    limit: int | None = Query(default=None, ge=1, le=500),
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "developer")),
) -> dict[str, list[Session]]:
    items = [_redact_session_raw_content(item) for item in session_repository.list_sessions(user.tenant_id, limit=limit)]
    return {"items": items}


@router.get("/{session_id}", response_model=SessionDetail)
def get_session(
    session_id: UUID,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "candidate")),
) -> SessionDetail:
    session = _get_session_for_tenant(session_id, user.tenant_id)
    if user.role == "candidate" and session.candidate_id != user.user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    if user.role == "candidate":
        frozen = require_candidate_session_accessible(session)
        # At the deadline, the next read freezes the last committed state.
        frozen = frozen or freeze_expired_session_if_due(
            str(session_id), tenant_id=user.tenant_id
        )
        if frozen is not None:
            session = frozen
    try:
        instrument = require_instrument_snapshot(session.instrument_snapshot)
    except InstrumentSnapshotError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    payload = _redact_session_raw_content(session).model_dump(mode="json")
    policy = dict(payload.get("policy") or {})
    policy["dictation_mode"] = effective_workspace_dictation_mode(payload)
    policy["preflight_acknowledged"] = has_candidate_preflight_acknowledgement(session_id)
    if is_cowork_workspace_session(policy):
        try:
            policy["cowork_brief"] = compute_cowork_brief_from_snapshot(
                instrument,
                session_id=str(session_id),
            )
        except CoworkBriefError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
    payload["policy"] = policy
    payload["next_attempt_session_id"] = next_assessment_attempt_session_id(policy, tenant_id=user.tenant_id)
    payload["task_prompt"] = str(instrument["task_prompt"])
    case_payload = instrument.get("case")
    if not isinstance(case_payload, dict):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="session_instrument_snapshot_malformed:case",
        )
    workspace_modes = case_payload.get("workspace_modes")
    if not isinstance(workspace_modes, list):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="session_instrument_snapshot_malformed:workspace_modes",
        )
    payload["workspace_modes"] = [str(mode) for mode in workspace_modes]
    simulation_spec = instrument.get("simulation_spec")
    if not isinstance(simulation_spec, dict):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="session_instrument_snapshot_malformed:simulation_spec",
        )
    payload["simulation_spec"] = simulation_spec
    payload.update(visible_timebox_fields(session, user))
    if "html" in payload["workspace_modes"]:
        frozen_case = CaseSpec.model_validate(
            {
                key: value
                for key, value in case_payload.items()
                if key != "workspace_modes"
            }
        )
        policy.setdefault(
            "html_work_surface",
            html_work_surface_from_case(frozen_case),
        )
        payload["policy"] = policy
    payload["scenario_slug"] = get_session_scenario_slug(user.tenant_id, str(session.task_family_id))
    return SessionDetail.model_validate(payload)


@router.get(
    "/{session_id}/scoring-job",
    response_model=CandidateJobStatus | JobStatus,
)
def get_session_scoring_job(
    session_id: UUID,
    request: Request,
    response: Response,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "candidate")),
) -> CandidateJobStatus | JobStatus:
    """Resolve a session's latest scoring job by session id (not job id).

    The candidate debrief calls this on a 409 so a permanently-failed scoring run
    surfaces its failure instead of polling 'in progress' forever, even when the
    score_job_id query param was dropped (re-open / bookmark / refresh).
    """
    version = read_poll_version(session_id, user, "scoring-job")
    if unchanged := poll_not_modified(request, version, session_id, user, "scoring-job"):
        return unchanged
    session = get_session_access_for_user(session_id, user)
    if user.role == "candidate":
        freeze_expired_session_if_due(str(session_id), tenant_id=user.tenant_id, session=session)
    job = get_latest_job_for_target(
        user.tenant_id, target_type="session", target_id=str(session_id), job_type="score"
    )
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No scoring job for this session")
    set_poll_etag(response, version, session_id, user, "scoring-job")
    if user.role == "candidate":
        return candidate_job_status(job)
    return job


@router.post("/{session_id}/events", response_model=EventIngestResponse, status_code=status.HTTP_202_ACCEPTED)
def ingest_events(
    session_id: UUID,
    payload: EventsIngestRequest,
    user: UserContext = Depends(require_roles("candidate")),
) -> EventIngestResponse:
    session = _get_session_for_tenant(session_id, user.tenant_id)
    if session.candidate_id != user.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    require_candidate_session_accessible(session)
    require_candidate_session_mutable(session)

    if any(event.event_type in {"candidate_paste", "tab_visibility_changed", "window_focus_changed"}
           for event in payload.events):
        from app.repositories.session_clock import session_timebox_anchor

        if session_timebox_anchor(session) is None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="attempt_not_running")

    sanitized_events = [
        sanitize_event_payload_for_raw_content_policy(event)
        for event in payload.events
    ]
    require_assessment_preflight_for_events(session_id, session, sanitized_events)
    if any(
        event.event_type == "candidate_preflight_acknowledged"
        for event in sanitized_events
    ):
        accepted = session_repository.append_candidate_preflight_events(
            session_id,
            sanitized_events,
            defer_timebox_until_tour=should_defer_timebox_until_tour(session),
        )
    else:
        accepted = session_repository.append_events(
            session_id, sanitized_events, producer="session_ingest", guard=refuse_paused_append
        )
    tour_termination = next(
        (
            event
            for event in sanitized_events
            if event.event_type == "cowork_tour_terminated"
        ),
        None,
    )
    if tour_termination is not None:
        record_cowork_tour_termination(
            session_id,
            tenant_id=user.tenant_id,
            reason=tour_termination.payload.reason,
        )
    # AEDT-prep: the first time the candidate acknowledges the notice card, stamp
    # the session so downstream score/review snapshots can carry the timestamp
    # forward. Idempotent — later acknowledgements never reset an existing value.
    if session.notice_delivered_at is None and any(
        getattr(event, "event_type", None) == "notice_acknowledged" for event in sanitized_events
    ):
        session_repository.record_notice_delivered(session_id, tenant_id=user.tenant_id, at=datetime.now(timezone.utc))
    session_digest_service.refresh(session_id, tenant_id=user.tenant_id, force=False)
    audit(user, "ingest", "event", str(session_id), {"count": len(payload.events)})
    return EventIngestResponse(accepted=accepted)


@router.get("/{session_id}/events", response_model=SessionEventListResponse)
def list_session_events(
    session_id: UUID,
    limit: int = Query(100, ge=1, le=500),
    cursor: int = Query(0, ge=0),
    event_type: str | None = Query(None),
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "candidate")),
) -> SessionEventListResponse:
    session = _get_session_for_tenant(session_id, user.tenant_id)
    if user.role == "candidate" and session.candidate_id != user.user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    if user.role == "candidate":
        require_candidate_session_accessible(session)

    events = session_repository.list_events(session_id)
    if user.role != "candidate":
        events = [event for event in events if event["event_type"] not in PAUSE_EVENTS]
    if event_type:
        events = [event for event in events if str(event.get("event_type", "")) == event_type]

    total = len(events)
    page = events[cursor : cursor + limit]
    next_cursor = cursor + limit if cursor + limit < total else None

    items = []
    for event in page:
        payload = event.get("payload", {}) if isinstance(event.get("payload"), dict) else {}
        if user.role == "candidate":
            payload = redact_evaluator_only_payload_keys(payload)
        items.append(
            SessionEvent(
                event_type=str(event.get("event_type", "")),
                payload=payload,
                timestamp=event.get("created_at") or datetime.now(timezone.utc).isoformat(),
            )
        )
    return SessionEventListResponse(items=items, next_cursor=next_cursor, limit=limit, total=total)


@router.get("/{session_id}/score-preflight", response_model=CandidateScoringPreflightResponse)
def score_preflight(
    session_id: UUID,
    user: UserContext = Depends(require_roles("candidate")),
) -> CandidateScoringPreflightResponse:
    session = _get_session_for_tenant(session_id, user.tenant_id)
    if session.candidate_id != user.user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    require_candidate_session_accessible(session)
    if not is_assessment_session(session):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Candidate score preflight is only available for candidate assessments")
    require_candidate_scoring_worker_ready(user.tenant_id)
    coverage, missing_event_groups = assessment_event_coverage(
        session_repository.list_events(session_id),
    )
    return CandidateScoringPreflightResponse(
        status="ready",
        detail=CANDIDATE_SCORING_WORKER_READY_DETAIL,
        event_coverage=coverage,
        missing_event_groups=missing_event_groups,
        expected_event_groups=assessment_expected_event_groups(),
    )


def _session_submit_response(
    session: Session,
    *,
    score_job_id: UUID | None,
) -> SessionSubmitResponse:
    redacted = _redact_session_raw_content(session)
    return SessionSubmitResponse.model_validate(
        {
            **redacted.model_dump(mode="python"),
            "score_job_id": score_job_id,
        }
    )


@router.post("/{session_id}/submit", response_model=SessionSubmitResponse)
def submit_session(
    session_id: UUID,
    payload: SessionSubmitRequest,
    user: UserContext = Depends(require_roles("candidate")),
) -> SessionSubmitResponse:
    existing = _get_session_for_tenant(session_id, user.tenant_id)
    if existing.candidate_id != user.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    require_submit_access(existing)
    if refusal := mutation_refusal(existing):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=SUBMIT_PAUSED_DETAIL if refusal == PAUSED_DETAIL else refusal,
        )
    assessment_session = is_assessment_session(existing)
    if existing.status in {"submitted", "scored"}:
        score_job_id = None
        if assessment_session:
            existing_score_job = get_submit_owned_live_score_job(
                user.tenant_id,
                session_id=str(session_id),
            )
            if existing_score_job is None:
                if existing.status == "scored":
                    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="assessment_score_job_missing")
                require_candidate_scoring_worker_ready(user.tenant_id)
            if existing.status == "submitted":
                existing_score_job = repair_repeat_submit(existing, existing_score_job)
            score_job_id = existing_score_job.job_id if existing_score_job else None
        return _session_submit_response(existing, score_job_id=score_job_id)
    require_candidate_session_mutable(existing)
    should_emit_submission = existing.status not in {"submitted", "scored"}
    require_assessment_preflight_acknowledgement(session_id, existing)
    selected_cowork_deliverables = None
    if is_cowork_workspace_session(existing.policy):
        selection_events = session_repository.list_events(session_id)
        selection_position = cowork_selection_stream_position(selection_events)
        try:
            selected_cowork_deliverables = select_cowork_submission_deliverables(
                existing.instrument_snapshot,
                session_id=str(session_id),
                tenant_id=user.tenant_id,
                events=selection_events,
            )
        except CoworkSubmissionGateError as exc:
            if exc.integrity_reason is not None:
                session_repository.append_events(
                    session_id,
                    [
                        {
                            "event_type": (
                                "candidate_workspace_submission_integrity_failed"
                            ),
                            "payload": {
                                "error_code": exc.code,
                                "integrity_reason": exc.integrity_reason,
                            },
                        }
                    ],
                    producer="session_lifecycle",
                )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "detail": exc.detail,
                    "error_code": exc.code,
                    "error_detail": exc.code,
                },
            ) from exc
        except CoworkBriefError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        if payload.primary_deliverable_id is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Candidate Workspace submissions do not accept a primary "
                    "deliverable"
                ),
            )

    existing_payload = existing.model_dump(mode="json")
    # The internal instrument snapshot is excluded from public serialization,
    # so preserve it explicitly when rebuilding the submitted session.
    existing_payload["instrument_snapshot"] = existing.instrument_snapshot
    merged = {
        **existing_payload,
        "status": "submitted",
        "submit_source": "participant",
        # WS19 P-2: stamped with the status write — the freeze reconciler's
        # quiet period measures from this instant, so a normal submit is
        # never mistaken for a crashed freeze mid-write.
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    requirements = _submission_requirements_for_session(existing)
    if not requirements.async_oral_defense_required:
        oral_error = oral_requirements_error(existing)
        if oral_error and not session_allows_fixture_oral_seed(existing):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=oral_error)

    primary_deliverable = None
    defense_session = None
    submission_text = (
        render_cowork_submission(selected_cowork_deliverables)
        if selected_cowork_deliverables is not None
        else payload.final_response or ""
    )
    if payload.primary_deliverable_id is not None:
        primary_deliverable = get_deliverable(payload.primary_deliverable_id)
        if primary_deliverable is None or primary_deliverable.get("session_id") != str(session_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Primary deliverable not found")
        submission_text = render_deliverable_submission_text(primary_deliverable)

    if requirements.primary_deliverable_type:
        if payload.primary_deliverable_id is None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Sessions with a primary deliverable require that deliverable before submit")
        if primary_deliverable is None or primary_deliverable.get("status") != "submitted":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Primary deliverable must be submitted before session submit")
        if not _primary_deliverable_type_matches(requirements.primary_deliverable_type, primary_deliverable):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Primary deliverable type does not match session requirements")
        merged_policy = dict(existing.policy)
        merged_policy.setdefault("primary_deliverable_type", requirements.primary_deliverable_type)
        merged_policy["primary_deliverable_id"] = str(payload.primary_deliverable_id)
        if requirements.async_oral_defense_required:
            merged_policy["async_oral_defense_required"] = True
            merged_policy.setdefault("oral_defense_required", False)
        if requirements.async_oral_defense_required and not merged_policy.get("defense_session_id"):
            defense_session = build_defense_session(existing)
            merged_policy["defense_session_id"] = str(defense_session.id)
        merged["policy"] = merged_policy

    submitted_text = (
        submission_text
        if selected_cowork_deliverables is not None
        else submission_text or payload.final_response
    )
    if submitted_text:
        merged["final_response"] = submitted_text

    session = Session.model_validate(merged)
    if assessment_session:
        require_candidate_scoring_worker_ready(user.tenant_id)
    submit_events: list[dict] = [
        {
            "event_type": "session_submitted",
            "payload": {
                "source": "candidate_submit",
                "has_submission_text": bool(submission_text.strip()),
                "submission_length": len(submission_text),
                "raw_content_retained": _raw_content_opted_in(existing.policy),
                "primary_deliverable_id": str(payload.primary_deliverable_id)
                if payload.primary_deliverable_id is not None
                else None,
                **(
                    {
                        "workspace_deliverables": [
                            {
                                "deliverable_key": deliverable.key,
                                "artifact_id": deliverable.artifact_id,
                                "revision_id": deliverable.revision_id,
                                "content_hash": deliverable.content_hash,
                            }
                            for deliverable in selected_cowork_deliverables
                        ]
                    }
                    if selected_cowork_deliverables is not None
                    else {}
                ),
            },
        }
    ]
    if submitted_text and str(submitted_text).strip():
        # WS10 A2: capture the submitted body by reference — the raw text stays
        # in sessions.final_response (a purgeable store), never in the event.
        submit_events.append(
            {
                "event_type": "final_response_captured",
                "payload": content_reference(
                    store="sessions",
                    key=str(session_id),
                    field="final_response",
                    body=str(submitted_text),
                ),
            }
        )
    finalized = finalize_submission(session, events=submit_events, defense_session=defense_session, submit={
        "from_statuses": CANDIDATE_MUTABLE_SESSION_STATUSES,
        "values": {"submit_source": "participant", "updated_at": session.updated_at}, "read": existing_payload,
        "built": merged, "expected_artifact_revisions": None if selected_cowork_deliverables is None else {
            item.artifact_id: item.revision_id for item in selected_cowork_deliverables},
        "expected_selection_position": None if selected_cowork_deliverables is None else selection_position,
    })
    transition = finalized.transition
    if transition.revision_changed:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="workspace_revision_changed_during_submit")
    if not transition.applied:
        if transition.status == "void":
            require_candidate_session_accessible(_get_session_for_tenant(session_id, user.tenant_id))
        # WS19 P-2: the timebox freeze won the finalization race.
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CANDIDATE_SESSION_MUTATION_CLOSED_DETAIL)
    score_job_id = None if finalized.score_job is None else finalized.score_job.job_id
    from app.services.session_segments import enqueue_session_segments

    enqueue_session_segments(session_id, tenant_id=user.tenant_id)
    session_digest_service.refresh(session_id, tenant_id=user.tenant_id, force=True)
    if should_emit_submission:
        emit_session_submitted(session)
    audit(user, "submit", "session", str(session_id))
    return _session_submit_response(session, score_job_id=score_job_id)


@router.post("/{session_id}/mode", response_model=Session)
def set_session_assistant_mode(
    session_id: UUID,
    payload: SessionModeRequest,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "developer")),
) -> Session:
    existing = _get_session_for_tenant(session_id, user.tenant_id)
    requested_mode = payload.mode
    if requested_mode == "assessment_no_ai" and is_cowork_workspace_session(
        existing.policy
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "detail": (
                    "Turning off the AI assistant is not supported for "
                    "Candidate Workspace sessions."
                ),
                "error_code": "assistant_mode_unsupported_for_workspace_runtime",
                "error_detail": "assistant_mode_unsupported_for_workspace_runtime",
            },
        )

    session_repository.set_policy_value(session_id, tenant_id=user.tenant_id, key="assistant_mode", value=requested_mode)
    audit(user, "set_mode", "session", str(session_id), {"assistant_mode": requested_mode})
    return _redact_session_raw_content(_get_session_for_tenant(session_id, user.tenant_id))


@router.post("/{session_id}/feedback-instance/{instance_id}/displayed", status_code=204)
def feedback_instance_displayed(
    session_id: UUID,
    instance_id: UUID,
    payload: FeedbackInstanceDisplayedRequest,
    user: Annotated[UserContext, Depends(require_roles("candidate"))],
) -> Response:
    record_feedback_instance_displayed(
        session_id=session_id, instance_id=instance_id, tenant_id=user.tenant_id,
        candidate_id=user.user_id, outcome=payload.outcome, failure_code=payload.failure_code,
    )
    return Response(status_code=204)
