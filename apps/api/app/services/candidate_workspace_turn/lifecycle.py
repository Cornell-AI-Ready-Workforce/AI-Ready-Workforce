from __future__ import annotations

from datetime import datetime, timedelta, timezone
from math import ceil
from typing import Any, Callable
from uuid import NAMESPACE_URL, UUID, uuid5

from app.core.config import get_settings
from app.core.security import UserContext
from app.core.workspace_errors import WorkspaceConflictError
from app.providers.workspace_turn_cancellation import publish_turn_stop, turn_stop_key
from app.services.candidate_workspace import workspace_service
from app.repositories.session_clock import PAUSED_DETAIL, timebox_paused
from app.repositories.runtime import session_repository
from app.services.candidate_workspace_turn.errors import (
    CandidateWorkspaceAssistantTurnError,
    _AssistantTurnAlreadyCancelled,
    _AssistantTurnAlreadyFinished,
)
from app.services.candidate_workspace_turn.events import (
    _append_event, _event_position, _reject_append_if_cancelled, _reject_if_terminal,
)
from app.services.candidate_workspace_turn.turn_lease import RELEASE_AFTER_SECONDS, TURN_LEASE_LOST, lease_remaining

# A crashed API process cannot finish its turns. Without lease proof of the crash
# (turn_lease), a conversation read or the next start settles the orphan after this window.
ASSISTANT_TURN_ORPHAN_TTL = timedelta(minutes=15)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _assistant_turn_stale_after() -> timedelta:
    # The 35 s margin covers the tool calls and the saves around the turn's model time.
    return timedelta(seconds=max(90.0, get_settings().assistant_turn_request_timeout_seconds + 35.0))


def _active_assistant_turn_starts(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    starts: list[dict[str, Any]] = []
    terminal_turn_ids: set[str] = set()
    for event in events:
        payload = event.get("payload")
        if not isinstance(payload, dict):
            continue
        assistant_turn_id = payload.get("assistant_turn_id")
        if not isinstance(assistant_turn_id, str) or not assistant_turn_id.strip():
            continue
        if event.get("event_type") == "assistant_turn_started":
            starts.append(event)
        elif event.get("event_type") in {
            "assistant_turn_cancelled",
            "assistant_turn_completed",
            "assistant_turn_failed",
        }:
            terminal_turn_ids.add(assistant_turn_id)
    active = [
        event
        for event in starts
        if event["payload"]["assistant_turn_id"] not in terminal_turn_ids
    ]
    if len(active) > 1:
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_state_malformed"
        )
    return active


def _coerce_datetime(raw: Any) -> datetime:
    try:
        value = raw if isinstance(raw, datetime) else datetime.fromisoformat(str(raw))
    except (TypeError, ValueError) as exc:
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_state_malformed"
        ) from exc
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _event_occurred_at(event: dict[str, Any]) -> datetime:
    return _coerce_datetime(event.get("occurred_at") or event.get("created_at"))


def _assistant_turn_started_at(event: dict[str, Any]) -> datetime:
    occurred_at = event.get("occurred_at")
    if isinstance(occurred_at, datetime):
        started_at = occurred_at
    elif isinstance(occurred_at, str):
        try:
            started_at = datetime.fromisoformat(occurred_at)
        except ValueError as exc:
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            ) from exc
    else:
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_state_malformed"
        )
    if started_at.tzinfo is None or started_at.utcoffset() is None:
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_state_malformed"
        )
    return started_at.astimezone(timezone.utc)


def assistant_turn_orphan_expires_at(started_at: datetime) -> datetime:
    return started_at.astimezone(timezone.utc) + max(ASSISTANT_TURN_ORPHAN_TTL, _assistant_turn_stale_after())


TURN_ACTIVITY = {
    "assistant_workspace_tool_requested", "assistant_workspace_tool_completed", "assistant_workspace_tool_failed",
    "assistant_changeset_prepare_requested", "assistant_changeset_prepare_completed", "assistant_changeset_prepare_failed",
    "assistant_turn_resume_claimed",
}


def record_turn_lease_lost(session_id: UUID | str, *, turn_id: str, request_message_id: str) -> None:
    """Keep the 15-minute rule for a live turn whose process cannot renew its lease."""
    try:
        _append_event(
            UUID(str(session_id)),
            TURN_LEASE_LOST,
            {"actor_type": "assistant", "assistant_turn_id": turn_id, "request_message_id": request_message_id},
            producer_event_id=f"turn-lease-lost:{turn_id}",
            guard=_reject_if_terminal(turn_id=turn_id),
        )
    except (_AssistantTurnAlreadyCancelled, _AssistantTurnAlreadyFinished):
        pass


class _TurnAdvanced(Exception):
    """Work committed after the reader loaded an apparently abandoned turn."""


def _guard_assistant_turn_start(session_id: UUID) -> None:
    events = session_repository.list_events(session_id)
    active_starts = _active_assistant_turn_starts(events)
    if not active_starts:
        return
    active_start = active_starts[0]
    if settle_orphaned_assistant_turn(session_id, active_start, events) is not None:
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_in_progress"
        )


def _reject_start_if_other_turn_active(
    *,
    turn_id: str,
    request_message_id: str,
) -> Callable[[list[dict[str, Any]]], None]:
    """Start-append guard: veto a cancelled turn or a start beside another active turn.

    Runs under the session row lock, so two distinct starts that both passed
    the unlocked ``_guard_assistant_turn_start`` cannot both append.
    """
    reject_if_cancelled = _reject_append_if_cancelled(
        turn_id=turn_id,
        request_message_id=request_message_id,
    )

    def guard(current_events: list[dict[str, Any]]) -> None:
        if timebox_paused(current_events):
            raise CandidateWorkspaceAssistantTurnError(PAUSED_DETAIL)
        reject_if_cancelled(current_events)
        if any(
            event["payload"]["assistant_turn_id"] != turn_id
            for event in _active_assistant_turn_starts(current_events)
        ):
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_in_progress"
            )

    return guard


def settle_orphaned_assistant_turn(
    session_id: UUID,
    active_start: dict[str, Any],
    events: list[dict[str, Any]],
) -> datetime | None:
    """Return when to check an active turn again. On settlement or a concurrent advance, reload the turn."""
    earliest = assistant_turn_orphan_expires_at(_assistant_turn_started_at(active_start))
    payload = active_start["payload"]
    assistant_turn_id = str(payload["assistant_turn_id"])
    request_message_id = payload.get("request_message_id")
    if not isinstance(request_message_id, str) or not request_message_id.strip():
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_state_malformed"
        )

    def deadline(rows: list[dict[str, Any]]) -> tuple[datetime, bool]:
        """When the turn can be released, and whether a lease can still bring that forward."""
        latest = max((
            _event_occurred_at(row) for row in rows
            if row["event_type"] in TURN_ACTIVITY
            and isinstance(data := row.get("payload"), dict)
            and data.get("assistant_turn_id") == assistant_turn_id
            and data.get("request_message_id") == request_message_id
        ), default=None)
        limit = max(earliest, latest + _assistant_turn_stale_after()) if latest else earliest
        if any(
            row["event_type"] == TURN_LEASE_LOST
            and isinstance(data := row.get("payload"), dict)
            and data.get("assistant_turn_id") == assistant_turn_id
            for row in rows
        ):
            return limit, False
        remaining = lease_remaining(assistant_turn_id)
        return (limit, True) if remaining is None else (min(limit, _now_utc() + remaining), False)

    expiry, recheck = deadline(events)
    if _now_utc() < expiry:
        # The key can appear after an unreadable moment. A longer validator would hide a later crash.
        return min(expiry, _now_utc() + timedelta(seconds=RELEASE_AFTER_SECONDS)) if recheck else expiry

    def still_idle(current: list[dict[str, Any]]) -> None:
        _reject_if_terminal(turn_id=assistant_turn_id)(current)
        # Read the clock last: a lease deadline of "now" must not look like the future.
        if deadline(current)[0] > _now_utc():
            raise _TurnAdvanced

    try:
        _append_event(
            session_id,
            "assistant_turn_failed",
            {
                "actor_type": "assistant",
                "assistant_turn_id": assistant_turn_id,
                "request_message_id": request_message_id,
                "error_code": "assistant_turn_orphaned",
            },
            producer_event_id=f"assistant-turn-terminal:{assistant_turn_id}",
            guard=still_idle,
        )
    except (_AssistantTurnAlreadyCancelled, _AssistantTurnAlreadyFinished, _TurnAdvanced):
        pass
    return None


def _require_request_message(
    *,
    session_id: UUID,
    tenant_id: str,
    candidate_id: str,
    request_message_id: str,
) -> tuple[Any, dict[str, Any]]:
    session = session_repository.get_session(session_id)
    if (
        session is None
        or session.tenant_id != tenant_id
        or str(session.candidate_id) != str(candidate_id)
    ):
        raise CandidateWorkspaceAssistantTurnError("request_message_not_found")
    try:
        message = workspace_service.get_message(request_message_id)
    except WorkspaceConflictError as exc:
        raise CandidateWorkspaceAssistantTurnError("request_message_not_found") from exc
    if (
        str(message.get("tenant_id")) != tenant_id
        or str(message.get("session_id")) != str(session_id)
        or message.get("role") != "candidate"
        or message.get("created_by_actor") != "candidate"
        or not str(message.get("body") or "").strip()
    ):
        raise CandidateWorkspaceAssistantTurnError("request_message_not_found")
    return session, message


def cancel_candidate_workspace_assistant_turn(
    *,
    session_id: UUID,
    user: UserContext,
    request_message_id: str,
    retry_of_assistant_turn_id: str | None = None,
) -> dict[str, str]:
    _require_request_message(
        session_id=session_id,
        tenant_id=user.tenant_id,
        candidate_id=user.user_id,
        request_message_id=request_message_id,
    )
    events = session_repository.list_events(session_id)
    if retry_of_assistant_turn_id is not None:
        _require_failed_turn_for_retry(
            session_id=session_id,
            request_message_id=request_message_id,
            candidate_id=user.user_id,
            retry_of_assistant_turn_id=retry_of_assistant_turn_id,
        )
        turn_id = _assistant_retry_turn_id(
            session_id,
            request_message_id,
            retry_of_assistant_turn_id,
        )
        starts = [
            event
            for event in events
            if event.get("event_type") == "assistant_turn_started"
            and isinstance(event.get("payload"), dict)
            and event["payload"].get("assistant_turn_id") == turn_id
        ]
        stage = "endpoint" if starts else "pre_start"
    else:
        starts = [
            event
            for event in events
            if event.get("event_type") == "assistant_turn_started"
            and isinstance(event.get("payload"), dict)
            and event["payload"].get("request_message_id") == request_message_id
        ]
        if starts:
            latest_start = max(starts, key=_event_position)
            turn_id = str(
                latest_start["payload"].get("assistant_turn_id") or ""
            ).strip()
            stage = "endpoint"
            if not turn_id:
                raise CandidateWorkspaceAssistantTurnError(
                    "assistant_turn_state_malformed"
                )
        else:
            turn_id = _assistant_turn_id(session_id, request_message_id)
            stage = "pre_start"
    linked_terminal = [
        event
        for event in events
        if event.get("event_type")
        in {
            "assistant_turn_cancelled",
            "assistant_turn_completed",
            "assistant_turn_failed",
        }
        and isinstance(event.get("payload"), dict)
        and event["payload"].get("assistant_turn_id") == turn_id
    ]

    def signal_cancelled() -> dict[str, str]:
        # Each caller has observed a committed Stop marker.
        longest_window = max(ASSISTANT_TURN_ORPHAN_TTL, _assistant_turn_stale_after())
        publish_turn_stop(
            turn_stop_key(user.tenant_id, str(session_id), turn_id),
            ttl_seconds=ceil(longest_window.total_seconds()) + 1,
        )
        return {"turn_id": turn_id, "status": "cancelled"}

    if any(
        event.get("event_type") == "assistant_turn_cancelled"
        for event in linked_terminal
    ):
        return signal_cancelled()
    if linked_terminal:
        return {"turn_id": turn_id, "status": "already_finished"}
    # The marker append re-checks under the session row lock so a completion
    # or failure written concurrently by the turn service wins the race: the
    # marker is refused and this returns already_finished instead of leaving a
    # cancelled + completed double terminal.
    marker_payload = {
        "assistant_turn_id": turn_id,
        "request_message_id": request_message_id,
        "cancelled_at": _now_utc().isoformat(),
        "stage": stage,
    }
    if retry_of_assistant_turn_id is not None:
        marker_payload["retry_of_assistant_turn_id"] = (
            retry_of_assistant_turn_id
        )
    try:
        _append_event(
            session_id,
            "assistant_turn_cancelled",
            marker_payload,
            producer_event_id=f"assistant-turn-cancelled:{turn_id}",
            guard=_reject_if_terminal(turn_id=turn_id),
        )
    except _AssistantTurnAlreadyCancelled:
        pass
    except _AssistantTurnAlreadyFinished:
        return {"turn_id": turn_id, "status": "already_finished"}
    return signal_cancelled()


def _assistant_turn_id(session_id: UUID, request_message_id: str) -> str:
    return str(
        uuid5(
            NAMESPACE_URL,
            f"aiw:candidate-workspace-assistant-turn:{session_id}:{request_message_id}",
        )
    )


def _assistant_retry_turn_id(
    session_id: UUID,
    request_message_id: str,
    retry_of_assistant_turn_id: str,
) -> str:
    return str(
        uuid5(
            NAMESPACE_URL,
            "aiw:candidate-workspace-assistant-turn-retry:"
            f"{session_id}:{request_message_id}:{retry_of_assistant_turn_id}",
        )
    )


def _original_assistant_turn_id(
    session_id: UUID,
    request_message_id: str,
    events: list[dict[str, Any]],
) -> str:
    retry_turn_ids = {
        event["payload"].get("assistant_turn_id")
        for event in events
        if event.get("event_type") == "assistant_turn_retry_requested"
        and isinstance(event.get("payload"), dict)
        and event["payload"].get("request_message_id") == request_message_id
    }
    original_started = [
        event
        for event in events
        if event.get("event_type") == "assistant_turn_started"
        and isinstance(event.get("payload"), dict)
        and event["payload"].get("request_message_id") == request_message_id
        and event["payload"].get("assistant_turn_id") not in retry_turn_ids
    ]
    if len(original_started) > 1:
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_state_malformed"
        )
    if not original_started:
        return _assistant_turn_id(session_id, request_message_id)
    turn_id = str(
        original_started[0]["payload"].get("assistant_turn_id") or ""
    ).strip()
    if not turn_id:
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_state_malformed"
        )
    return turn_id


def _require_failed_turn_for_retry(
    *,
    session_id: UUID,
    request_message_id: str,
    candidate_id: str,
    retry_of_assistant_turn_id: str,
) -> None:
    events = session_repository.list_events(session_id)
    linked = [
        event
        for event in events
        if event.get("event_type")
        in {
            "assistant_turn_started",
            "assistant_turn_cancelled",
            "assistant_turn_completed",
            "assistant_turn_failed",
        }
        and isinstance(event.get("payload"), dict)
        and event["payload"].get("assistant_turn_id")
        == retry_of_assistant_turn_id
    ]
    started = [
        event
        for event in linked
        if event.get("event_type") == "assistant_turn_started"
    ]
    if not started:
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_retry_not_found"
        )
    if len(started) != 1:
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_state_malformed"
        )
    started_payload = started[0]["payload"]
    if (
        started_payload.get("request_message_id") != request_message_id
        or started_payload.get("candidate_id") != candidate_id
    ):
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_retry_mismatch"
        )

    terminal = [
        event
        for event in linked
        if event.get("event_type")
        in {
            "assistant_turn_cancelled",
            "assistant_turn_completed",
            "assistant_turn_failed",
        }
    ]
    if len(terminal) > 1:
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_state_malformed"
        )
    if terminal and terminal[0].get("event_type") == "assistant_turn_cancelled":
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_retry_cancelled"
        )
    if not terminal or terminal[0].get("event_type") != "assistant_turn_failed":
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_retry_not_failed"
        )
    terminal_payload = terminal[0]["payload"]
    if (
        terminal_payload.get("request_message_id") != request_message_id
        or _event_position(started[0]) >= _event_position(terminal[0])
    ):
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_state_malformed"
        )


def _assistant_tool_invocation_id(turn_id: str, step_index: int) -> str:
    return str(
        uuid5(
            NAMESPACE_URL,
            f"aiw:candidate-workspace-assistant-tool:{turn_id}:{step_index}",
        )
    )
