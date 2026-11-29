from __future__ import annotations

from typing import Any, Callable
from uuid import UUID

from app.repositories.runtime import session_repository
from app.services.candidate_workspace_turn.errors import (
    CandidateWorkspaceAssistantTurnError,
    _AssistantTurnAlreadyCancelled,
    _AssistantTurnAlreadyFinished,
    _AssistantTurnCancelled,
    _RecordedCandidateWorkspaceAssistantTurnError,
)


def _has_cancel_marker(
    events: list[dict[str, Any]],
    *,
    turn_id: str,
    request_message_id: str,
) -> bool:
    for event in events:
        if event.get("event_type") != "assistant_turn_cancelled":
            continue
        payload = event.get("payload")
        if (
            not isinstance(payload, dict)
            or payload.get("assistant_turn_id") != turn_id
        ):
            continue
        if payload.get("request_message_id") != request_message_id:
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        return True
    return False


def _reject_append_if_cancelled(
    *,
    turn_id: str,
    request_message_id: str,
) -> Callable[[list[dict[str, Any]]], None]:
    """Append guard: veto a turn write if it was cancelled or orphaned.

    Runs under the session row lock, so a marker already committed for the turn
    atomically vetoes the guarded append.
    """

    def guard(current_events: list[dict[str, Any]]) -> None:
        if _has_cancel_marker(
            current_events,
            turn_id=turn_id,
            request_message_id=request_message_id,
        ):
            raise _AssistantTurnCancelled
        for event in current_events:
            payload = event.get("payload")
            if (
                event.get("event_type") == "assistant_turn_failed"
                and isinstance(payload, dict)
                and payload.get("assistant_turn_id") == turn_id
                and payload.get("error_code") in {
                    "assistant_turn_orphaned", "candidate_workspace_mutation_closed",
                }
            ):
                raise _RecordedCandidateWorkspaceAssistantTurnError(
                    payload["error_code"]
                )

    return guard


def _reject_if_terminal(
    *,
    turn_id: str,
) -> Callable[[list[dict[str, Any]]], None]:
    """Append guard for cancellation or expiry: veto an already ended turn.

    Runs under the session row lock, so a concurrent completion, failure, or
    cancellation that already committed prevents a second terminal.
    """

    def guard(current_events: list[dict[str, Any]]) -> None:
        for event in current_events:
            payload = event.get("payload")
            if not isinstance(payload, dict):
                continue
            if payload.get("assistant_turn_id") != turn_id:
                continue
            event_type = event.get("event_type")
            if event_type == "assistant_turn_cancelled":
                raise _AssistantTurnAlreadyCancelled
            if event_type in {"assistant_turn_completed", "assistant_turn_failed"}:
                raise _AssistantTurnAlreadyFinished

    return guard


def _event_position(event: dict[str, Any]) -> int:
    value = event.get("stream_position")
    if type(value) is not int or value < 1:
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_state_malformed"
        )
    return value


def _persona_event_fields(session: Any, *, history_truncated: bool | None = None) -> dict[str, Any]:
    persona = (session.instrument_snapshot or {}).get("assistant_persona", "legacy")
    fields: dict[str, Any] = {"assistant_persona": persona}
    if persona == "generic_v3" and history_truncated is not None:
        fields["history_truncated"] = history_truncated
    return fields


def _append_event(
    session_id: UUID,
    event_type: str,
    payload: dict[str, Any],
    *,
    producer: str = "assistant",
    producer_event_id: str | None = None,
    guard: Callable[[list[dict[str, Any]]], None] | None = None,
) -> int:
    if event_type.startswith("assistant_turn_") and "assistant_persona" not in payload:
        session = session_repository.get_session(session_id)
        payload = {**payload, **_persona_event_fields(session)}
    # Every terminal checks cancellation and orphan failure under the session
    # row lock, so a late worker cannot overwrite either settled outcome.
    if guard is None and event_type in {
        "assistant_turn_completed",
        "assistant_turn_failed",
    }:
        turn_id = payload.get("assistant_turn_id")
        request_message_id = payload.get("request_message_id")
        if (
            isinstance(turn_id, str)
            and turn_id
            and isinstance(request_message_id, str)
            and request_message_id
        ):
            guard = _reject_append_if_cancelled(
                turn_id=turn_id,
                request_message_id=request_message_id,
            )
    event = {"event_type": event_type, "payload": payload}
    if producer_event_id is not None:
        event["producer_event_id"] = producer_event_id
    return session_repository.append_events(
        session_id,
        [event],
        producer=producer,
        guard=guard,
    )
