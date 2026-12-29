from __future__ import annotations

from math import ceil
from app.events.timebox import PAUSE_EVENTS, pause_intervals
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from uuid import UUID

from app.events.scoring_evidence import scoring_evidence_projection
from app.repositories.runtime import session_repository
from app.repositories.timebox_events import list_timebox_events

PAUSED_DETAIL = "candidate_session_paused"
SUBMIT_PAUSED_DETAIL = "candidate_session_submit_paused"
TIME_EXPIRED_DETAIL = "candidate_session_time_expired"
TIMEBOX_TOUR_HARD_CAP_SECONDS = 180


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _session_policy(session: Any) -> dict[str, Any]:
    policy = (
        session.get("policy")
        if isinstance(session, dict)
        else getattr(session, "policy", None)
    )
    return policy if isinstance(policy, dict) else {}


def _session_id(session: Any) -> str:
    raw = session.get("id") if isinstance(session, dict) else getattr(session, "id", None)
    return str(raw)


def _session_started_event(session_id: str, *, events: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    if events is None:
        events = list_timebox_events(session_id, event_types=("session_started",))
    return next(
        (
            event
            for event in scoring_evidence_projection(events)
            if event.get("event_type") == "session_started"
        ),
        None,
    )


def session_started_in(db, session_id: str) -> bool:
    """Start is final even while the tour defers the timer."""
    events = list_timebox_events(session_id, event_types=("session_started",), db=db)
    return _session_started_event(session_id, events=events) is not None


def _event_occurred_at(event: dict[str, Any] | None) -> datetime | None:
    if event is None:
        return None
    occurred_at = event.get("occurred_at")
    try:
        if isinstance(occurred_at, datetime):
            parsed = occurred_at
        elif isinstance(occurred_at, str) and occurred_at.strip():
            parsed = datetime.fromisoformat(occurred_at)
        else:
            return None
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _first_event(session_id: str, event_type: str, *, events: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    if events is None:
        events = list_timebox_events(session_id, event_types=(event_type,))
    return next(
        (
            event
            for event in events
            if event.get("event_type") == event_type
        ),
        None,
    )


def _persist_timebox_anchor(
    session_id: str,
    *,
    anchor_at: datetime,
    source: str,
) -> datetime:
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "session_timebox_started",
                "occurred_at": anchor_at,
                "payload": {"source": source},
            }
        ],
        producer="session_lifecycle",
        unique_event_types=frozenset({"session_timebox_started"}),
    )
    stored_at = _event_occurred_at(
        _first_event(session_id, "session_timebox_started")
    )
    if stored_at is None:
        raise RuntimeError("session_timebox_anchor_not_persisted")
    return stored_at


def record_cowork_tour_termination(
    session_id: str | UUID,
    *,
    tenant_id: str,
    reason: Literal["completed", "skipped", "escaped"],
) -> datetime | None:
    """Convert a client tour hint into one server-authoritative clock anchor."""
    session = session_repository.get_session(UUID(str(session_id)))
    if session is None or session.tenant_id != tenant_id:
        return None
    resolved_id = str(session.id)
    if _first_event(resolved_id, "session_timebox_tour_deferred") is None:
        return _event_occurred_at(_session_started_event(resolved_id))
    existing = _event_occurred_at(
        _first_event(resolved_id, "session_timebox_started")
    )
    if existing is not None:
        return existing
    ready_at = _event_occurred_at(_session_started_event(resolved_id))
    if ready_at is None:
        return None
    cap_at = ready_at + timedelta(seconds=TIMEBOX_TOUR_HARD_CAP_SECONDS)
    anchor_at = max(ready_at, min(_now(), cap_at))
    source = "tour_hard_cap" if anchor_at == cap_at else f"tour_{reason}"
    return _persist_timebox_anchor(
        resolved_id,
        anchor_at=anchor_at,
        source=source,
    )


def session_timebox_anchor(
    session: Any, *, events: list[dict[str, Any]] | None = None, persist: bool = True,
) -> datetime | None:
    """Return the immutable attempt anchor, persisting a due hint/cap lazily."""
    session_id = _session_id(session)
    if events is None:
        events = list_timebox_events(session_id)
    started_at = _event_occurred_at(_session_started_event(session_id, events=events))
    if started_at is None:
        return None
    if _first_event(session_id, "session_timebox_tour_deferred", events=events) is None:
        return started_at

    stored_at = _event_occurred_at(
        _first_event(session_id, "session_timebox_started", events=events)
    )
    if stored_at is not None:
        return stored_at

    cap_at = started_at + timedelta(seconds=TIMEBOX_TOUR_HARD_CAP_SECONDS)
    hint = _first_event(session_id, "cowork_tour_terminated", events=events)
    hint_at = _event_occurred_at(hint)
    if hint_at is not None:
        anchor_at = max(started_at, min(hint_at, cap_at))
        if not persist:
            return anchor_at
        reason = (hint.get("payload") or {}).get("reason")
        source = (
            "tour_hard_cap"
            if anchor_at == cap_at
            else f"tour_{reason}"
        )
        return _persist_timebox_anchor(
            session_id,
            anchor_at=anchor_at,
            source=source,
        )
    if _now() >= cap_at:
        if not persist:
            return cap_at
        return _persist_timebox_anchor(
            session_id,
            anchor_at=cap_at,
            source="tour_hard_cap",
        )
    return None


def timebox_started(session: Any, *, events: list[dict] | None = None) -> bool:
    """A deferred tour can still have no timer even after session_started."""
    return session_timebox_anchor(session, events=events, persist=False) is not None


def timebox_paused(events: list[dict]) -> bool:
    for event in reversed(events):
        if event["event_type"] in PAUSE_EVENTS:
            return event["event_type"] == "session_timebox_paused"
    return False


def _transitions(events: list[dict]):
    for event in events:
        if event["event_type"] in PAUSE_EVENTS:
            at = _event_occurred_at(event)
            if at is None:
                raise ValueError("session_timebox_transition_time_invalid")
            yield event["event_type"], at


def timebox_fields(
    session: Any, *, events: list[dict] | None = None, now: datetime | None = None,
) -> dict[str, Any]:
    """Read one clock snapshot. A locked caller supplies events and never starts a second transaction."""
    fields: dict[str, Any] = {
        "timebox_state": "running", "timebox_deadline_at": None, "timebox_remaining_seconds": None,
    }
    limit = _session_policy(session).get("time_limit_minutes")
    if type(limit) is not int or limit <= 0:
        return fields
    persist = events is None
    if events is None:
        events = list_timebox_events(_session_id(session))
    anchor = session_timebox_anchor(session, events=events, persist=persist)
    if anchor is None:
        return fields
    pauses = pause_intervals(_transitions(events))
    deadline = anchor + timedelta(minutes=limit) + pauses.duration
    current = pauses.opened_at or now or _now()
    fields["timebox_remaining_seconds"] = max(0, ceil((deadline - current).total_seconds()))
    if pauses.opened_at is not None:
        fields["timebox_state"] = "paused"
    else:
        fields["timebox_deadline_at"] = deadline
        if current >= deadline:
            fields["timebox_state"] = "expired"
    return fields


def session_deadline(session: Any, *, events: list[dict] | None = None) -> datetime | None:
    return timebox_fields(session, events=events)["timebox_deadline_at"]


def session_remaining_seconds(
    session: Any, *, events: list[dict] | None = None, now: datetime | None = None,
) -> int | None:
    return timebox_fields(session, events=events, now=now)["timebox_remaining_seconds"]


def mutation_refusal(session: Any, *, events: list[dict] | None = None) -> str | None:
    state = timebox_fields(session, events=events)["timebox_state"]
    if state == "paused":
        return PAUSED_DETAIL
    if state == "expired":
        return TIME_EXPIRED_DETAIL
    return None


def session_time_expired(
    session: Any, *, events: list[dict[str, Any]] | None = None
) -> bool:
    return mutation_refusal(session, events=events) == TIME_EXPIRED_DETAIL
