from typing import Any
from uuid import UUID

from fastapi import HTTPException, status

from app.core.candidate_session import (
    ASSESSMENT_PARTICIPANT_REVOKED_DETAIL,
    CANDIDATE_SESSION_MUTATION_CLOSED_DETAIL,
    CANDIDATE_MUTABLE_SESSION_STATUSES,
)


def require_candidate_session_accessible(session: Any) -> Any:
    """Fail closed when a participant's voided session is accessed by candidate APIs."""
    session_status = (
        session.get("status")
        if isinstance(session, dict)
        else getattr(session, "status", None)
    )
    participant_revoked = False
    frozen = None
    policy = (
        session.get("policy")
        if isinstance(session, dict)
        else getattr(session, "policy", None)
    )
    participant_id = (
        policy.get("assessment_participant_id")
        if isinstance(policy, dict)
        else None
    )
    if participant_id:
        try:
            from app.repositories.store import store

            participant = store.assessment_participants.get(
                UUID(str(participant_id))
            )
        except ValueError:
            participant = None
        participant_revoked = bool(
            participant is not None and participant.get("revoked_at")
        )
        if participant is not None:
            from app.services.assessment_runs_access import require_assessment_participant_accessible

            frozen = require_assessment_participant_accessible(participant)
    if session_status == "void" or participant_revoked:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            # COPY? Existing participant-facing revocation detail.
            detail=ASSESSMENT_PARTICIPANT_REVOKED_DETAIL,
        )

    return frozen

def require_candidate_session_mutable(session: Any) -> None:
    """Allow candidate-authored evidence only while the session is active."""
    require_candidate_session_accessible(session)
    session_status = (
        session.get("status")
        if isinstance(session, dict)
        else getattr(session, "status", None)
    )
    if str(session_status or "").strip().lower() not in CANDIDATE_MUTABLE_SESSION_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=CANDIDATE_SESSION_MUTATION_CLOSED_DETAIL,
        )
    from app.repositories.session_clock import mutation_refusal
    if refusal := mutation_refusal(session):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=refusal,
        )
    require_session_assessment_run_open(session)


def require_session_assessment_run_open(session: Any) -> None:
    """WS19 P-3 (D87): a closed run's sessions are finalized — mutations fail
    closed even if the close sweep has not reached (or could not freeze) this
    session."""
    policy = (
        session.get("policy")
        if isinstance(session, dict)
        else getattr(session, "policy", None)
    )
    run_id = (
        policy.get("assessment_run_id") if isinstance(policy, dict) else None
    )
    if not run_id:
        return
    from app.repositories.store import store

    try:
        run = store.assessment_runs.get(UUID(str(run_id)))
    except ValueError:
        run = None
    if run is not None and run.get("status") == "closed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=CANDIDATE_SESSION_MUTATION_CLOSED_DETAIL,
        )


def require_candidate_write_access(session: Any) -> None:
    """Appeals and ratings stay available after submission, including a run close during a pause."""
    from app.repositories.session_clock import PAUSED_DETAIL, mutation_refusal

    require_candidate_session_accessible(session)
    if session.status in CANDIDATE_MUTABLE_SESSION_STATUSES and mutation_refusal(session) == PAUSED_DETAIL:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=PAUSED_DETAIL)


def refuse_paused_append(events: list[dict]) -> None:
    from app.repositories.session_clock import PAUSED_DETAIL, timebox_paused

    if timebox_paused(events):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=PAUSED_DETAIL)
