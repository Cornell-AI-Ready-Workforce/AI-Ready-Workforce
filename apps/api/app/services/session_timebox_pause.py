"""Serialize candidate clock transitions with saves, assistant starts and finalization."""

from math import ceil
from uuid import UUID

from fastapi import HTTPException

from app.core.candidate_session import CANDIDATE_MUTABLE_SESSION_STATUSES
from app.db import router
from app.events import build_stream_events
from app.repositories import session_clock, session_reads, timebox_events
from app.repositories.store import store
from app.services.candidate_workspace_turn.lifecycle import (
    CandidateWorkspaceAssistantTurnError,
    _active_assistant_turn_starts,
)

_CLOCK_AND_TURNS = (
    *timebox_events.TIMEBOX_EVENT_TYPES,
    "assistant_turn_started", "assistant_turn_completed", "assistant_turn_failed", "assistant_turn_cancelled",
)


def pause_session_timebox(session_id: UUID, *, tenant_id: str) -> dict:
    return _transition(session_id, tenant_id=tenant_id, pause=True)


def resume_session_timebox(session_id: UUID, *, tenant_id: str) -> dict:
    return _transition(session_id, tenant_id=tenant_id, pause=False)


def _transition(session_id: UUID, *, tenant_id: str, pause: bool) -> dict:
    with router.get_session_for_current_tenant() as db:
        session = session_reads.lock_session(db, tenant_id, session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        if session.status not in CANDIDATE_MUTABLE_SESSION_STATUSES:
            raise HTTPException(status_code=409, detail="candidate_workspace_mutation_closed")
        events = timebox_events.list_timebox_events(session_id, event_types=_CLOCK_AND_TURNS, db=db)
        now = session_clock._now()
        fields = session_clock.timebox_fields(session, events=events, now=now)
        if pause != (fields["timebox_state"] == "paused"):
            if pause:
                if fields["timebox_deadline_at"] is None:
                    raise HTTPException(status_code=409, detail="attempt_not_running")
                if fields["timebox_state"] == "expired":
                    raise HTTPException(status_code=409, detail=session_clock.TIME_EXPIRED_DETAIL)
                try:
                    if _active_assistant_turn_starts(events):
                        raise HTTPException(status_code=409, detail="assistant_turn_in_progress")
                except CandidateWorkspaceAssistantTurnError as exc:
                    raise HTTPException(status_code=409, detail=str(exc)) from exc
            # Both halves of a pair use the same number. Count only after locking the session.
            number = sum(event["event_type"] == "session_timebox_paused" for event in events) + int(pause)
            action = "paused" if pause else "resumed"
            event = {
                "event_type": f"session_timebox_{action}",
                "producer_event_id": f"session-timebox-{action}:{session_id}:{number}",
                "occurred_at": now,
                "payload": {},
            }
            batch = build_stream_events([event], producer="session_lifecycle")
            store.session_events.append_batch_in(db, session_id, batch)
            fields = session_clock.timebox_fields(session, events=[*events, event], now=now)
            db.commit()
        seconds = fields["timebox_remaining_seconds"]
        return {**fields, "time_remaining_minutes": None if seconds is None else ceil(seconds / 60)}
