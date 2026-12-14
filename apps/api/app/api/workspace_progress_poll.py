"""Progress validators expire at clock transitions without rereading events."""
from datetime import datetime, timedelta
from uuid import UUID

from fastapi import Request, Response

from app.api.polling import poll_etag, poll_not_modified
from app.core.security import UserContext
from app.services import candidate_workspace, session_timebox
from app.repositories import session_clock


def _etag(version: str, session_id: UUID, user: UserContext, remaining_expiry: str, state_expiry: str, state: str) -> str:
    clock = f"{remaining_expiry};{state_expiry};{state}"
    tag = poll_etag(version, session_id, user, "progress", clock)
    return f'{tag[:-1]};clock={clock}"'


def progress_not_modified(request: Request, version: str, session_id: UUID, user: UserContext) -> Response | None:
    for value in request.headers.get("if-none-match", "").split(","):
        candidate = value.strip().removeprefix("W/")
        _, separator, clock = candidate.removesuffix('"').partition(";clock=")
        if not separator:
            continue
        parts = clock.split(";")
        if len(parts) != 3 or candidate != _etag(version, session_id, user, *parts):
            continue
        try:
            expired = any(
                expiry != "-" and (
                    (parsed := datetime.fromisoformat(expiry)).tzinfo is None or now >= parsed
                )
                for expiry, now in zip(parts[:2], (candidate_workspace._now_utc(), session_clock._now()), strict=True)
            )
        except ValueError:
            continue
        if not expired:
            return poll_not_modified(request, candidate)
    return None


def progress_etag(
    version: str, session_id: UUID, user: UserContext, *, session: dict, events: list[dict],
    remaining: int | None, deadline: datetime | None, state: session_timebox.TimeboxState,
) -> str:
    remaining_expiry: datetime | None = None
    state_expiry: datetime | None = None
    if deadline is not None:
        if remaining is not None and remaining > 0:
            remaining_expiry = deadline - timedelta(minutes=remaining - 1)
        if state == "running":
            state_expiry = deadline
    elif state != "paused" and remaining is not None:
        # A deferred tour has no deadline yet. Its hard cap is the next
        # clock-only change; tour termination itself changes the fingerprint.
        started = session_clock._event_occurred_at(
            session_clock._session_started_event(str(session_id), events=events)
        )
        if started is not None:
            state_expiry = started + timedelta(seconds=session_clock.TIMEBOX_TOUR_HARD_CAP_SECONDS)
    if state == "expired" and session["status"] in session_timebox._MUTABLE_STATUSES:
        # A lost finalization write must retry on the next poll. A fixed past
        # instant (the deadline) keeps the tag stable, so the late check can
        # still answer 304 after the retry instead of returning 200 every poll.
        state_expiry = deadline or session_clock._now()
    if session["status"] == "submitted":
        # Retry interrupted lifecycle/side-effect writes after the existing
        # quiet period, even when no writer changes the fingerprint.
        # Must change together with session_timebox._reconcile_interrupted_freeze.
        updated_at = session["updated_at"]
        if isinstance(updated_at, str):
            updated_at = datetime.fromisoformat(updated_at)
        quiet_end = updated_at + timedelta(seconds=session_timebox._RECONCILE_QUIET_SECONDS)
        if quiet_end > session_clock._now() or not any(event["event_type"] == "session_submitted" for event in events):
            state_expiry = min(state_expiry, quiet_end) if state_expiry is not None else quiet_end
    return _etag(
        version, session_id, user,
        remaining_expiry.isoformat() if remaining_expiry is not None else "-",
        state_expiry.isoformat() if state_expiry is not None else "-",
        state,
    )
