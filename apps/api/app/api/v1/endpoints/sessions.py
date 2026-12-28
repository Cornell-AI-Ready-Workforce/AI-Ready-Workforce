from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.api.deps import (
    require_roles,
)
from app.api.post_submit_poll import poll_not_modified, read_poll_version, set_poll_etag
from app.api.v1.endpoints import feedback_chat, session_records
from app.api.v1.endpoints.session_access import _get_session_for_tenant, get_session_access_for_user
from app.api.v1.endpoints.session_records import (
    primary_deliverable_type_matches,
    raw_content_opted_in,
    redact_session_raw_content,
    session_submit_response,
    submission_requirements_for_session,
)
from app.core.candidate_session import (
    CANDIDATE_MUTABLE_SESSION_STATUSES,
    CANDIDATE_SESSION_MUTATION_CLOSED_DETAIL,
)
from app.core.security import UserContext
from app.events import content_reference
from app.events.timebox import PAUSE_EVENTS
from app.repositories.audit import audit
from app.repositories.runtime import session_repository
from app.repositories.session_clock import (
    PAUSED_DETAIL,
    SUBMIT_PAUSED_DETAIL,
    mutation_refusal,
    record_cowork_tour_termination,
)
from app.schemas.jobs import (
    CandidateJobStatus,
    JobStatus,
)
from app.schemas.sessions import (
    EventIngestResponse,
    EventsIngestRequest,
    Session,
    SessionModeRequest,
    SessionSubmitRequest,
    SessionSubmitResponse,
)
from app.services.analytics_events import emit_session_submitted
from app.services.assessment_preflight import (
    is_assessment_session,
    require_assessment_preflight_acknowledgement,
    require_assessment_preflight_for_events,
)
from app.services.candidate_scoring_preflight import (
    require_candidate_scoring_worker_ready,
)
from app.services.candidate_session_access import (
    refuse_paused_append,
    require_candidate_session_accessible,
    require_candidate_session_mutable,
)
from app.services.cowork_brief import (
    CoworkBriefError,
    CoworkSubmissionGateError,
    cowork_selection_stream_position,
    render_cowork_submission,
    select_cowork_submission_deliverables,
)
from app.services.cowork_session import is_cowork_workspace_session
from app.services.defense_session import build_defense_session
from app.services.deliverable_utils import get_deliverable, render_deliverable_submission_text
from app.services.jobs import (
    candidate_job_status,
    get_latest_job_for_target,
)
from app.services.memory import session_digest_service
from app.services.oral_responses import oral_requirements_error, session_allows_fixture_oral_seed
from app.services.raw_content_retention import (
    sanitize_event_payload_for_raw_content_policy,
)
from app.services.score_submission import get_submit_owned_live_score_job
from app.services.session_finalization import finalize_submission, repair_repeat_submit, require_submit_access
from app.services.session_timebox import (
    freeze_expired_session_if_due,
    should_defer_timebox_until_tour,
)

router = APIRouter(prefix="/v1/sessions", tags=["sessions"])
router.include_router(feedback_chat.router)
router.add_api_route("", session_records.create_session, methods=["POST"], status_code=status.HTTP_201_CREATED)
router.add_api_route("", session_records.list_sessions, methods=["GET"])
router.add_api_route("/{session_id}", session_records.get_session, methods=["GET"])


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
            session_id, sanitized_events, producer="session_ingest",
            guard=refuse_paused_append, guard_event_types=PAUSE_EVENTS,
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


router.add_api_route("/{session_id}/events", session_records.list_session_events, methods=["GET"])
router.add_api_route("/{session_id}/score-preflight", session_records.score_preflight, methods=["GET"])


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
        return session_submit_response(existing, score_job_id=score_job_id)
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
    requirements = submission_requirements_for_session(existing)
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
        if not primary_deliverable_type_matches(requirements.primary_deliverable_type, primary_deliverable):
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
                "raw_content_retained": raw_content_opted_in(existing.policy),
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
    return session_submit_response(session, score_job_id=score_job_id)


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
    return redact_session_raw_content(_get_session_for_tenant(session_id, user.tenant_id))


router.add_api_route(
    "/{session_id}/feedback-instance/{instance_id}/displayed",
    session_records.feedback_instance_displayed,
    methods=["POST"],
    status_code=204,
)
