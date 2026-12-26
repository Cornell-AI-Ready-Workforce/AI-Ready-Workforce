from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from app.providers.contracts import (
    AssistantToolExchange,
)
from app.content.candidate_workspace_identity import canonical_tool_result
from app.services.candidate_workspace_tool_invocations import (
    CandidateWorkspaceToolInvocationError,
    invocation_exchange,
    list_turn_invocations,
)
from app.services.candidate_workspace_tool_registry import (
    MUTATION_WORKSPACE_TOOL_NAMES,
    PERSISTED_WORKSPACE_TOOL_NAMES,
)
from app.services.candidate_workspace_turn.errors import CandidateWorkspaceAssistantTurnError
from app.services.candidate_workspace_turn.events import _append_event, _event_position, _reject_if_terminal
from app.services.candidate_workspace_turn.interaction_tools import (
    _interaction_tool_error_result,
    _normalize_question_arguments,
    _successful_question,
)
from app.services.candidate_workspace_turn.replay_validation import recoverable_change
from app.services.candidate_workspace_turn.lifecycle import (
    TURN_ACTIVITY, _assistant_tool_invocation_id, _assistant_turn_stale_after, _coerce_datetime, _event_occurred_at,
)
from app.services.candidate_workspace_turn.turn_lease import lease_remaining


@dataclass(frozen=True)
class _AssistantTurnResumeState:
    turn_id: str
    tool_history: tuple[AssistantToolExchange, ...]
    pending_invocation: dict[str, Any] | None = None
    failed_error_code: str | None = None


def _tool_resume_state(
    *,
    session_id: UUID,
    tenant_id: str,
    request_message_id: str,
    turn_id: str,
    started: dict[str, Any],
    linked: list[dict[str, Any]],
) -> tuple[_AssistantTurnResumeState, list[dict[str, Any]]]:
    try:
        rows = list_turn_invocations(
            tenant_id=tenant_id,
            session_id=str(session_id),
            assistant_turn_id=turn_id,
            request_message_id=request_message_id,
        )
    except CandidateWorkspaceToolInvocationError as exc:
        raise CandidateWorkspaceAssistantTurnError(str(exc)) from exc

    tool_event_types = {
        "assistant_workspace_tool_requested",
        "assistant_workspace_tool_completed",
        "assistant_workspace_tool_failed",
    }
    tool_events = [
        event for event in linked if event.get("event_type") in tool_event_types
    ]
    if tool_events and not rows:
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_state_malformed"
        )

    by_step: dict[int, list[dict[str, Any]]] = {}
    for event in tool_events:
        payload = event.get("payload")
        step_index = payload.get("step_index") if isinstance(payload, dict) else None
        if type(step_index) is not int or step_index < 0:
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        by_step.setdefault(step_index, []).append(event)
    if any(step_index >= len(rows) for step_index in by_step):
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_state_malformed"
        )

    history: list[AssistantToolExchange] = []
    pending: dict[str, Any] | None = None
    failed_error_code: str | None = None
    seen_provider_calls: set[str] = set()
    for step_index, row in enumerate(rows):
        if history and _successful_question(rows[step_index - 1]):
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        invocation_id = _assistant_tool_invocation_id(turn_id, step_index)
        provider_tool_call_id = str(row.get("provider_tool_call_id") or "")
        tool_name = str(row.get("tool_name") or "")
        if (
            row.get("invocation_id") != invocation_id
            or not provider_tool_call_id
            or provider_tool_call_id in seen_provider_calls
            or tool_name not in PERSISTED_WORKSPACE_TOOL_NAMES
        ):
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        seen_provider_calls.add(provider_tool_call_id)
        events = by_step.get(step_index, [])
        requested = [
            event
            for event in events
            if event.get("event_type") == "assistant_workspace_tool_requested"
        ]
        completed = [
            event
            for event in events
            if event.get("event_type") == "assistant_workspace_tool_completed"
        ]
        failed = [
            event
            for event in events
            if event.get("event_type") == "assistant_workspace_tool_failed"
        ]
        if len(requested) > 1 or len(completed) > 1 or len(failed) > 1:
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        common = {
            "assistant_turn_id": turn_id,
            "request_message_id": request_message_id,
            "assistant_tool_invocation_id": invocation_id,
            "provider_tool_call_id": provider_tool_call_id,
            "step_index": step_index,
            "tool_name": tool_name,
        }
        for event in events:
            payload = event.get("payload")
            if not isinstance(payload, dict) or any(
                payload.get(key) != value for key, value in common.items()
            ):
                raise CandidateWorkspaceAssistantTurnError(
                    "assistant_turn_state_malformed"
                )
        positions = [_event_position(started)]
        for event in [*requested, *completed, *failed]:
            positions.append(_event_position(event))
        if positions != sorted(positions) or len(set(positions)) != len(positions):
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )

        status = row.get("status")
        if status == "completed":
            if (
                failed
                or step_index != len(history)
                or (
                    tool_name in MUTATION_WORKSPACE_TOOL_NAMES
                    and not recoverable_change(row)
                    and step_index != len(rows) - 1
                )
            ):
                raise CandidateWorkspaceAssistantTurnError(
                    "assistant_turn_state_malformed"
                )
            try:
                exchange = invocation_exchange(row)
            except CandidateWorkspaceToolInvocationError as exc:
                raise CandidateWorkspaceAssistantTurnError(str(exc)) from exc
            if tool_name == "question":
                arguments = row.get("arguments")
                if not isinstance(arguments, dict):
                    raise CandidateWorkspaceAssistantTurnError(
                        "assistant_turn_state_malformed"
                    )
                expected_result: dict[str, Any] | None
                try:
                    expected_result = _normalize_question_arguments(arguments)
                except CandidateWorkspaceAssistantTurnError as exc:
                    expected_result = _interaction_tool_error_result(tool_name, str(exc))
                    if expected_result is None:
                        raise CandidateWorkspaceAssistantTurnError(
                            "assistant_turn_state_malformed"
                        ) from exc
                if row.get("result") != expected_result:
                    raise CandidateWorkspaceAssistantTurnError(
                        "assistant_turn_state_malformed"
                    )
            result_json = canonical_tool_result(row["result"])
            if completed:
                payload = completed[0]["payload"]
                if (
                    payload.get("result_sha256") != row.get("result_sha256")
                    or payload.get("result_bytes")
                    != len(result_json.encode("utf-8"))
                ):
                    raise CandidateWorkspaceAssistantTurnError(
                        "assistant_turn_state_malformed"
                    )
            history.append(exchange)
            continue
        if status == "requested":
            if completed or failed or step_index != len(rows) - 1:
                raise CandidateWorkspaceAssistantTurnError(
                    "assistant_turn_state_malformed"
                )
            pending = row
            continue
        if status == "failed":
            error_code = str(row.get("error_code") or "").strip()
            if completed or not error_code or step_index != len(rows) - 1:
                raise CandidateWorkspaceAssistantTurnError(
                    "assistant_turn_state_malformed"
                )
            if failed and failed[0]["payload"].get("error_code") != error_code:
                raise CandidateWorkspaceAssistantTurnError(
                    "assistant_turn_state_malformed"
                )
            failed_error_code = error_code
            continue
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_state_malformed"
        )

    return (
        _AssistantTurnResumeState(
            turn_id=turn_id,
            tool_history=tuple(history),
            pending_invocation=pending,
            failed_error_code=failed_error_code,
        ),
        rows,
    )


def _claim_stale_resume(
    *,
    session_id: UUID,
    request_message_id: str,
    turn_id: str,
    linked: list[dict[str, Any]],
    rows: list[dict[str, Any]],
) -> None:
    resume_events = sorted(
        [
            event
            for event in linked
            if event.get("event_type") == "assistant_turn_resume_claimed"
        ],
        key=_event_position,
    )
    for generation, event in enumerate(resume_events, start=1):
        payload = event.get("payload")
        if (
            not isinstance(payload, dict)
            or payload.get("assistant_turn_id") != turn_id
            or payload.get("request_message_id") != request_message_id
            or payload.get("resume_generation") != generation
        ):
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )

    activity_times = [_event_occurred_at(event) for event in linked]
    activity_times.extend(
        _coerce_datetime(value)
        for row in rows
        if (value := row.get("updated_at")) is not None
    )
    stale_after = _assistant_turn_stale_after()
    if (
        not activity_times
        or datetime.now(timezone.utc) - max(activity_times)
        < stale_after
    ):
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_in_progress"
        )

    last_position = max(map(_event_position, linked))

    def still_stale(current: list[dict[str, Any]]) -> None:
        _reject_if_terminal(turn_id=turn_id)(current)
        remaining = lease_remaining(turn_id)
        if remaining is not None and remaining > timedelta(0):
            raise CandidateWorkspaceAssistantTurnError("assistant_turn_in_progress")
        # The worker may have continued between the event snapshot and the claim.
        for event in reversed(current):
            if _event_position(event) <= last_position:
                break
            if event["event_type"] in TURN_ACTIVITY and event["payload"].get("assistant_turn_id") == turn_id:
                raise CandidateWorkspaceAssistantTurnError("assistant_turn_in_progress")

    generation = len(resume_events) + 1
    inserted = _append_event(
        session_id,
        "assistant_turn_resume_claimed",
        {
            "actor_type": "assistant",
            "assistant_turn_id": turn_id,
            "request_message_id": request_message_id,
            "resume_generation": generation,
        },
        producer_event_id=f"assistant-turn-resume:{turn_id}:{generation}",
        guard=still_stale,
    )
    if inserted != 1:
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_in_progress"
        )
