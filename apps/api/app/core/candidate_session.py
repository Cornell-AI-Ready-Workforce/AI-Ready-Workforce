from fastapi import HTTPException


ASSESSMENT_PARTICIPANT_REVOKED_DETAIL = "assessment participant access was revoked"
CANDIDATE_SESSION_MUTATION_CLOSED_DETAIL = "candidate_session_mutation_closed"
CANDIDATE_MUTABLE_SESSION_STATUSES = frozenset({"active", "ready", "in_progress"})


def require_mutable_start(session, _events) -> None:
    """The session can close after the request checks access but before the append locks it."""
    if session is not None and session.status == "void":
        raise HTTPException(410, ASSESSMENT_PARTICIPANT_REVOKED_DETAIL)
    if session is None or session.status not in CANDIDATE_MUTABLE_SESSION_STATUSES:
        raise HTTPException(409, CANDIDATE_SESSION_MUTATION_CLOSED_DETAIL)
