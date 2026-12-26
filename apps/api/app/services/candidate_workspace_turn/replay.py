from __future__ import annotations

from typing import Any
from uuid import UUID

from app.core.workspace_errors import WorkspaceConflictError
from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import session_repository
from app.services.candidate_workspace_turn.errors import (
    CandidateWorkspaceAssistantTurnError,
    _AssistantTurnAlreadyCancelled,
    _AssistantTurnAlreadyFinished,
    _AssistantTurnCancelled,
)
from app.services.candidate_workspace_turn.events import _append_event, _event_position
from app.services.candidate_workspace_turn.interaction_tools import _successful_question
from app.services.candidate_workspace_turn.lifecycle import TURN_ACTIVITY, settle_orphaned_assistant_turn
from app.services.candidate_workspace_turn.turn_lease import TURN_LEASE_LOST
from app.services.candidate_workspace_turn.replay_validation import (
    _prepare_chain_validators,
    interrupted_prepare,
    terminal_prepare_events,
)
from app.services.candidate_workspace_turn.resume import (
    _AssistantTurnResumeState,
    _claim_stale_resume,
    _tool_resume_state,
)


def _existing_outcome(
    *,
    session_id: UUID,
    tenant_id: str,
    request_message_id: str,
    turn_id: str,
    events: list[dict[str, Any]] | None = None,
    prior_tool_events: int | None = None,
) -> dict[str, Any] | _AssistantTurnResumeState | None:
    if events is None:
        events = session_repository.list_events(session_id)
    event_types = {
        "assistant_turn_started",
        "assistant_turn_cancelled",
        "assistant_turn_completed",
        "assistant_turn_failed",
        TURN_LEASE_LOST,
        *TURN_ACTIVITY,
    }
    linked = [
        event
        for event in events
        if event.get("event_type") in event_types
        and isinstance(event.get("payload"), dict)
        and event["payload"].get("request_message_id") == request_message_id
        and event["payload"].get("assistant_turn_id") == turn_id
    ]
    if not linked:
        return None

    def events_of_type(event_type: str) -> list[dict[str, Any]]:
        return [event for event in linked if event.get("event_type") == event_type]

    def position(event: dict[str, Any]) -> int:
        return _event_position(event)

    started_events = events_of_type("assistant_turn_started")
    terminal_events = [
        *events_of_type("assistant_turn_completed"),
        *events_of_type("assistant_turn_failed"),
    ]
    requested_events = events_of_type("assistant_changeset_prepare_requested")
    completed_events = events_of_type("assistant_changeset_prepare_completed")
    failed_events = events_of_type("assistant_changeset_prepare_failed")
    cancelled_events = events_of_type("assistant_turn_cancelled")
    if not started_events and cancelled_events:
        if (
            len(cancelled_events) != 1
            or terminal_events
            or len(linked) != 1
            or cancelled_events[0]["payload"].get("stage") != "pre_start"
        ):
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        return {"kind": "cancelled", "turn_id": turn_id}
    if len(started_events) != 1:
        raise CandidateWorkspaceAssistantTurnError("assistant_turn_state_malformed")
    started = started_events[0]
    started_payload = started["payload"]
    if started_payload.get("assistant_turn_id") != turn_id:
        raise CandidateWorkspaceAssistantTurnError("assistant_turn_state_malformed")

    if cancelled_events:
        if len(cancelled_events) != 1 or terminal_events:
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        cancelled = cancelled_events[0]
        cancelled_payload = cancelled["payload"]
        if (
            cancelled_payload.get("assistant_turn_id") != turn_id
            or cancelled_payload.get("request_message_id")
            != request_message_id
            or _event_position(started) >= _event_position(cancelled)
        ):
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        return {"kind": "cancelled", "turn_id": turn_id}

    if not terminal_events and settle_orphaned_assistant_turn(session_id, started, linked) is None:
        return _existing_outcome(
            session_id=session_id,
            tenant_id=tenant_id,
            request_message_id=request_message_id,
            turn_id=turn_id,
        )

    resume_state, invocation_rows = _tool_resume_state(
        session_id=session_id,
        tenant_id=tenant_id,
        request_message_id=request_message_id,
        turn_id=turn_id,
        started=started,
        linked=linked,
    )

    # The event list can predate a receipt commit. Each row has a request and each
    # closed row has a result event. Two commits can overtake consecutive reads.
    if not terminal_events:
        expected = 2 * len(invocation_rows) - int(resume_state.pending_invocation is not None)
        observed = sum(event["event_type"].startswith("assistant_workspace_tool_") for event in linked)
        if observed < expected and prior_tool_events is None:
            return _existing_outcome(
                session_id=session_id,
                tenant_id=tenant_id,
                request_message_id=request_message_id,
                turn_id=turn_id,
                prior_tool_events=observed,
            )
        if prior_tool_events is not None and prior_tool_events < observed < expected:
            raise CandidateWorkspaceAssistantTurnError("assistant_turn_in_progress")

    requested_events, failed_events = terminal_prepare_events(
        invocation_rows, requested_events, failed_events, position, started,
    )
    (require_turn_payload, require_prepare_chain, require_linked_changeset) = _prepare_chain_validators(
        completed_events=completed_events,
        failed_events=failed_events,
        invocation_rows=invocation_rows,
        position=position,
        request_message_id=request_message_id,
        requested_events=requested_events,
        session_id=session_id,
        started=started,
        tenant_id=tenant_id,
        turn_id=turn_id,
    )

    if not terminal_events:
        if len(requested_events) > 1 or len(completed_events) > 1 or len(failed_events) > 1:
            raise CandidateWorkspaceAssistantTurnError("assistant_turn_state_malformed")
        if completed_events:
            (
                completed_payload,
                requested_payload,
                mutation_row,
            ) = require_prepare_chain()
            require_linked_changeset(
                str(completed_payload["changeset_id"]),
                mutation_row,
            )
            try:
                _append_event(
                    session_id,
                    "assistant_turn_completed",
                    {
                        "actor_type": "assistant",
                        "assistant_turn_id": turn_id,
                        "request_message_id": request_message_id,
                        "provider_tool_call_id": requested_payload[
                            "provider_tool_call_id"
                        ],
                        "outcome_kind": "change_set",
                        "changeset_id": completed_payload["changeset_id"],
                    },
                    producer_event_id=f"assistant-turn-terminal:{turn_id}",
                )
            except _AssistantTurnCancelled:
                # Cancelled mid-repair: re-read so the cancelled terminal, not a
                # second completion, resolves the outcome.
                pass
            return _existing_outcome(
                session_id=session_id,
                tenant_id=tenant_id,
                request_message_id=request_message_id,
                turn_id=turn_id,
            )
        if failed_events:
            if len(requested_events) != 1 or completed_events:
                raise CandidateWorkspaceAssistantTurnError(
                    "assistant_turn_state_malformed"
                )
            requested = requested_events[0]
            failed = failed_events[0]
            requested_payload = require_turn_payload(requested)
            failed_payload = require_turn_payload(failed)
            tool_call_id = str(
                requested_payload.get("provider_tool_call_id") or ""
            ).strip()
            error_code = str(failed_payload.get("error_code") or "").strip()
            if (
                not tool_call_id
                or failed_payload.get("provider_tool_call_id") != tool_call_id
                or not error_code
                or not (position(started) < position(requested) < position(failed))
            ):
                raise CandidateWorkspaceAssistantTurnError(
                    "assistant_turn_state_malformed"
                )
            try:
                _append_event(
                    session_id,
                    "assistant_turn_failed",
                    {
                        "actor_type": "assistant",
                        "assistant_turn_id": turn_id,
                        "request_message_id": request_message_id,
                        "provider_tool_call_id": tool_call_id,
                        "error_code": error_code,
                    },
                    producer_event_id=f"assistant-turn-terminal:{turn_id}",
                )
            except _AssistantTurnCancelled:
                pass
            return _existing_outcome(
                session_id=session_id,
                tenant_id=tenant_id,
                request_message_id=request_message_id,
                turn_id=turn_id,
            )
        if requested_events:
            requested_payload = require_turn_payload(requested_events[0])
            if (
                not str(requested_payload.get("provider_tool_call_id") or "").strip()
                or position(started) >= position(requested_events[0])
            ):
                raise CandidateWorkspaceAssistantTurnError(
                    "assistant_turn_state_malformed"
                )
        elif completed_events or failed_events:
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        try:
            _claim_stale_resume(
                session_id=session_id, request_message_id=request_message_id, turn_id=turn_id,
                linked=linked, rows=invocation_rows,
            )
        except (_AssistantTurnAlreadyCancelled, _AssistantTurnAlreadyFinished):
            return _existing_outcome(
                session_id=session_id, tenant_id=tenant_id, request_message_id=request_message_id, turn_id=turn_id,
            )
        if resume_state.failed_error_code is not None:
            failed_row = invocation_rows[-1]
            failed_payload = {
                "actor_type": "assistant",
                "assistant_turn_id": turn_id,
                "request_message_id": request_message_id,
                "assistant_tool_invocation_id": failed_row["invocation_id"],
                "provider_tool_call_id": failed_row["provider_tool_call_id"],
                "step_index": failed_row["step_index"],
                "tool_name": failed_row["tool_name"],
                "error_code": resume_state.failed_error_code,
            }
            _append_event(
                session_id,
                "assistant_workspace_tool_failed",
                failed_payload,
                producer_event_id=(
                    "assistant-turn-tool-failed:"
                    f"{turn_id}:{failed_row['step_index']}"
                ),
            )
            try:
                _append_event(
                    session_id,
                    "assistant_turn_failed",
                    {
                        "actor_type": "assistant",
                        "assistant_turn_id": turn_id,
                        "request_message_id": request_message_id,
                        "error_code": resume_state.failed_error_code,
                    },
                    producer_event_id=f"assistant-turn-terminal:{turn_id}",
                )
            except _AssistantTurnCancelled:
                pass
            return _existing_outcome(
                session_id=session_id,
                tenant_id=tenant_id,
                request_message_id=request_message_id,
                turn_id=turn_id,
            )
        return resume_state

    if len(terminal_events) != 1:
        raise CandidateWorkspaceAssistantTurnError("assistant_turn_state_malformed")
    event = terminal_events[0]
    payload = require_turn_payload(event)
    if position(started) >= position(event):
        raise CandidateWorkspaceAssistantTurnError("assistant_turn_state_malformed")
    if event["event_type"] == "assistant_turn_failed":
        if completed_events:
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        if (
            len(requested_events) == 1 and not failed_events and invocation_rows
            and interrupted_prepare(invocation_rows[-1], requested_events[0], event, linked)
        ):
            raise CandidateWorkspaceAssistantTurnError(payload["error_code"])
        if requested_events or failed_events:
            if len(requested_events) != 1 or len(failed_events) != 1:
                raise CandidateWorkspaceAssistantTurnError(
                    "assistant_turn_state_malformed"
                )
            requested_payload = require_turn_payload(requested_events[0])
            failed_payload = require_turn_payload(failed_events[0])
            tool_call_id = str(
                requested_payload.get("provider_tool_call_id") or ""
            ).strip()
            if (
                not tool_call_id
                or failed_payload.get("provider_tool_call_id") != tool_call_id
                or payload.get("provider_tool_call_id") != tool_call_id
                or failed_payload.get("error_code") != payload.get("error_code")
                or not (
                    position(started)
                    < position(requested_events[0])
                    < position(failed_events[0])
                    < position(event)
                )
            ):
                raise CandidateWorkspaceAssistantTurnError(
                    "assistant_turn_state_malformed"
                )
        error_code = str(payload.get("error_code") or "").strip()
        if not error_code:
            raise CandidateWorkspaceAssistantTurnError("assistant_turn_state_malformed")
        raise CandidateWorkspaceAssistantTurnError(error_code)
    if payload.get("outcome_kind") == "assistant_message":
        message_id = str(payload.get("assistant_message_id") or "").strip()
        try:
            message = workspace_service.get_message(message_id)
        except WorkspaceConflictError as exc:
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            ) from exc
        raw_metadata = message.get("metadata")
        metadata: dict[str, Any] = (
            raw_metadata if isinstance(raw_metadata, dict) else {}
        )
        if (
            str(message.get("tenant_id")) != tenant_id
            or str(message.get("session_id")) != str(session_id)
            or message.get("role") != "assistant"
            or metadata.get("request_message_id") != request_message_id
            or metadata.get("assistant_turn_id") != turn_id
            or requested_events
            or completed_events
            or failed_events
        ):
            raise CandidateWorkspaceAssistantTurnError("assistant_turn_state_malformed")
        question_rows = [
            row for row in invocation_rows if _successful_question(row)
        ]
        if question_rows:
            if (
                len(question_rows) != 1
                or question_rows[0] is not invocation_rows[-1]
                or question_rows[0].get("status") != "completed"
            ):
                raise CandidateWorkspaceAssistantTurnError(
                    "assistant_turn_state_malformed"
                )
            question_row = question_rows[0]
            question = question_row.get("result")
            if not isinstance(question, dict):
                raise CandidateWorkspaceAssistantTurnError(
                    "assistant_turn_state_malformed"
                )
            expected_metadata = {
                "assistant_turn_id": turn_id,
                "request_message_id": request_message_id,
                "interaction_type": "question",
                "assistant_tool_invocation_id": question_row["invocation_id"],
                "provider_tool_call_id": question_row["provider_tool_call_id"],
                "question": question,
            }
            question_events = [
                linked_event
                for linked_event in linked
                if linked_event.get("event_type")
                in {
                    "assistant_workspace_tool_requested",
                    "assistant_workspace_tool_completed",
                }
                and isinstance(linked_event.get("payload"), dict)
                and linked_event["payload"].get(
                    "assistant_tool_invocation_id"
                )
                == question_row["invocation_id"]
            ]
            if (
                message.get("body") != question.get("prompt")
                or metadata != expected_metadata
                or payload.get("provider_tool_call_id")
                != question_row["provider_tool_call_id"]
                or [event["event_type"] for event in question_events]
                != [
                    "assistant_workspace_tool_requested",
                    "assistant_workspace_tool_completed",
                ]
            ):
                raise CandidateWorkspaceAssistantTurnError(
                    "assistant_turn_state_malformed"
                )
        elif metadata.get("interaction_type") == "question":
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        return {"kind": "assistant_message", "message": message}
    if payload.get("outcome_kind") == "change_set":
        completed_payload, _, mutation_row = require_prepare_chain(terminal=event)
        changeset_id = str(payload.get("changeset_id") or "").strip()
        changeset = require_linked_changeset(changeset_id, mutation_row)
        if (
            completed_payload.get("changeset_id") != changeset_id
        ):
            raise CandidateWorkspaceAssistantTurnError("assistant_turn_state_malformed")
        return {"kind": "change_set", "changeset": changeset}
    raise CandidateWorkspaceAssistantTurnError("assistant_turn_state_malformed")
