from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import HTTPException, status

from app.schemas.sessions import Session
from app.repositories import workspace_poll
from app.events.preflight import ASSESSMENT_PREFLIGHT_ACK_EVENT

ASSESSMENT_PREFLIGHT_REQUIRED_DETAIL = "assessment preflight acknowledgement required"
ASSESSMENT_PREFLIGHT_BOOTSTRAP_EVENTS = frozenset(
    {
        ASSESSMENT_PREFLIGHT_ACK_EVENT,
        "notice_acknowledged",
        "preflight_completed",
    }
)


def _session_policy(session: Session | dict[str, Any]) -> dict[str, Any]:
    policy = session.policy if isinstance(session, Session) else session.get("policy")
    return policy if isinstance(policy, dict) else {}


def is_assessment_session(session: Session | dict[str, Any]) -> bool:
    policy = _session_policy(session)
    return policy.get("assessment_mode") == "assessment"


def has_candidate_preflight_acknowledgement(
    session_id: UUID,
    *,
    events: list[dict[str, Any]] | None = None,
) -> bool:
    if events is None:
        return workspace_poll.has_preflight_acknowledgement(str(session_id))
    return any(str(event.get("event_type", "")) == ASSESSMENT_PREFLIGHT_ACK_EVENT for event in events)


def has_assessment_preflight_acknowledgement(session_id: UUID) -> bool:
    return has_candidate_preflight_acknowledgement(session_id)


def require_assessment_preflight_acknowledgement(session_id: UUID, session: Session | dict[str, Any]) -> None:
    if is_assessment_session(session) and not has_assessment_preflight_acknowledgement(session_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=ASSESSMENT_PREFLIGHT_REQUIRED_DETAIL,
        )


def require_assessment_preflight_for_events(session_id: UUID, session: Session | dict[str, Any], events: list[Any]) -> None:
    if not is_assessment_session(session) or has_assessment_preflight_acknowledgement(session_id):
        return

    event_types = {str(getattr(event, "event_type", "")).strip() for event in events}
    if event_types and event_types <= ASSESSMENT_PREFLIGHT_BOOTSTRAP_EVENTS:
        return

    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=ASSESSMENT_PREFLIGHT_REQUIRED_DETAIL,
    )
