from __future__ import annotations

from typing import Any, Callable
from uuid import UUID

from app.core.workspace_errors import WorkspaceConflictError
from app.services.candidate_workspace import workspace_service
from app.content.candidate_workspace_identity import tool_result_sha256
from app.services.candidate_workspace_tool_registry import (
    MUTATION_WORKSPACE_TOOL_NAMES,
)
from app.services.candidate_workspace_turn.errors import CandidateWorkspaceAssistantTurnError


def _prepare_chain_validators(
    *,
    completed_events: list[dict[str, Any]],
    failed_events: list[dict[str, Any]],
    invocation_rows: list[dict[str, Any]],
    position: Callable[[dict[str, Any]], int],
    request_message_id: str,
    requested_events: list[dict[str, Any]],
    session_id: UUID,
    started: dict[str, Any],
    tenant_id: str,
    turn_id: str,
) -> tuple[Callable[..., Any], Callable[..., Any], Callable[..., Any]]:
    def require_turn_payload(event: dict[str, Any]) -> dict[str, Any]:
        payload = event.get("payload")
        if (
            not isinstance(payload, dict)
            or payload.get("assistant_turn_id") != turn_id
            or payload.get("request_message_id") != request_message_id
        ):
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        return payload

    def require_prepare_chain(
        *, terminal: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        if (
            len(requested_events) != 1
            or len(completed_events) != 1
            or failed_events
        ):
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        requested = requested_events[0]
        completed = completed_events[0]
        requested_payload = require_turn_payload(requested)
        completed_payload = require_turn_payload(completed)
        mutation_rows = [
            row
            for row in invocation_rows
            if row.get("tool_name") in MUTATION_WORKSPACE_TOOL_NAMES
        ]
        if (
            len(mutation_rows) != 1
            or mutation_rows[0] is not invocation_rows[-1]
            or mutation_rows[0].get("status") != "completed"
            or not isinstance(mutation_rows[0].get("result"), dict)
        ):
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        mutation_row = mutation_rows[0]
        mutation_result = mutation_row["result"]
        tool_call_id = str(
            requested_payload.get("provider_tool_call_id") or ""
        ).strip()
        changeset_id = str(completed_payload.get("changeset_id") or "").strip()
        expected_tool_payload = {
            "assistant_tool_invocation_id": mutation_row["invocation_id"],
            "provider_tool_call_id": mutation_row["provider_tool_call_id"],
            "step_index": mutation_row["step_index"],
            "tool_name": mutation_row["tool_name"],
        }
        if (
            not tool_call_id
            or completed_payload.get("provider_tool_call_id") != tool_call_id
            or not changeset_id
            or any(
                requested_payload.get(key) != value
                or completed_payload.get(key) != value
                for key, value in expected_tool_payload.items()
            )
            or mutation_result.get("changeset_id") != changeset_id
            or mutation_result.get("operation_count")
            != completed_payload.get("operation_count")
            or mutation_result.get("instruction_length")
            != requested_payload.get("instruction_length")
            or not (
                position(started) < position(requested) < position(completed)
            )
        ):
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        if terminal is not None:
            terminal_payload = require_turn_payload(terminal)
            if (
                terminal_payload.get("provider_tool_call_id") != tool_call_id
                or terminal_payload.get("changeset_id") != changeset_id
                or position(completed) >= position(terminal)
            ):
                raise CandidateWorkspaceAssistantTurnError(
                    "assistant_turn_state_malformed"
                )
        return completed_payload, requested_payload, mutation_row

    def require_linked_changeset(
        changeset_id: str,
        mutation_row: dict[str, Any],
    ) -> dict[str, Any]:
        try:
            changeset = workspace_service.get_changeset(changeset_id)
        except WorkspaceConflictError as exc:
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            ) from exc
        arguments = mutation_row.get("arguments")
        result = mutation_row.get("result")
        supersede_pending = (
            arguments.get("supersede_pending", True)
            if isinstance(arguments, dict)
            else None
        )
        compiled_payload = {
            "summary": changeset.get("summary"),
            "rationale": changeset.get("rationale"),
            "operations": changeset.get("operations"),
            "supersede_pending": supersede_pending,
        }
        if (
            str(changeset.get("tenant_id")) != tenant_id
            or str(changeset.get("session_id")) != str(session_id)
            or changeset.get("created_by_actor") != "assistant"
            or not isinstance(supersede_pending, bool)
            or not isinstance(result, dict)
            or result.get("compiled_sha256")
            != tool_result_sha256(compiled_payload)
        ):
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        return changeset

    return require_turn_payload, require_prepare_chain, require_linked_changeset
