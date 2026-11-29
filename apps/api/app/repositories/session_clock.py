from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from uuid import UUID

from app.events.scoring_evidence import scoring_evidence_projection
from app.repositories.runtime import session_repository
from app.repositories.timebox_events import list_timebox_events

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


def session_timebox_anchor(session: Any, *, events: list[dict[str, Any]] | None = None) -> datetime | None:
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
        return _persist_timebox_anchor(
            session_id,
            anchor_at=cap_at,
            source="tour_hard_cap",
        )
    return None


def session_deadline(
    session: Any, *, events: list[dict[str, Any]] | None = None
) -> datetime | None:
    """The absolute freeze instant, or None while unenforceable.

    None when the session has no positive integer ``time_limit_minutes`` or
    has not started (the display path,
    ``candidate_workspace.session_time_remaining_minutes``, is the layer that
    errors loudly on malformed values — the guard never turns a malformed
    policy into a lockout).
    """
    policy = _session_policy(session)
    time_limit = policy.get("time_limit_minutes")
    if type(time_limit) is not int or time_limit <= 0:
        return None
    if events is None:
        anchor = session_timebox_anchor(session)
    else:
        # A caller holding the session lock must not open a second transaction
        # to persist the tour clock. Its existing events define the same anchor.
        by_type = {}
        for event in events:
            by_type.setdefault(event["event_type"], event)
        anchor = _event_occurred_at(next((
            event for event in scoring_evidence_projection(events)
            if event["event_type"] == "session_started"
        ), None))
        if anchor is not None and "session_timebox_tour_deferred" in by_type:
            stored = _event_occurred_at(by_type.get("session_timebox_started"))
            cap = anchor + timedelta(seconds=TIMEBOX_TOUR_HARD_CAP_SECONDS)
            hint = _event_occurred_at(by_type.get("cowork_tour_terminated"))
            if stored is not None:
                anchor = stored
            elif hint is not None:
                anchor = max(anchor, min(hint, cap))
            else:
                anchor = cap if _now() >= cap else None
    if anchor is None:
        return None
    return anchor + timedelta(minutes=time_limit)


def session_time_expired(
    session: Any, *, events: list[dict[str, Any]] | None = None
) -> bool:
    deadline = session_deadline(session, events=events)
    return deadline is not None and _now() >= deadline
