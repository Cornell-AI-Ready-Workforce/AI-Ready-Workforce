from __future__ import annotations

import json
from typing import Any, Callable
from uuid import UUID

from app.events.registry import build_stream_events
from app.core.security import UserContext
from app.providers.contracts import (
    AssistantToolExchange,
    AssistantTurnToolCallProviderOutput,
)
from app.services.ai_assistant_tools import (
    AssistantChangesetCompileError,
    AssistantToolError,
    ai_assistant_host,
    changeset_compile_error_result,
)
from app.services.assistant import (
    govern_assistant_text,
    _output_violates_candidate_policy,
    _sanitize_candidate_output,
)
from app.services.assistant_interaction import (
    record_assistant_text_outcome,
    record_assistant_tool_outcome,
)
from app.core.workspace_errors import WorkspaceConflictError
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_tool_invocations import (
    CandidateWorkspaceToolInvocationError,
    changeset_id_for_invocation,
    complete_changeset_tool_invocation,
    complete_tool_invocation,
    fail_changeset_tool_invocation,
    request_tool_invocation,
)
from app.services.candidate_workspace_tool_registry import (
    MUTATION_WORKSPACE_TOOL_NAMES,
)
from app.content.deck_html_rules import REFUSAL_MESSAGES as DECK_REFUSAL_MESSAGES
from app.content.formats.output_html_v1 import shared_parses
from app.content.formats.refusals import OUTPUT_REFUSAL_MESSAGES
from app.services.assistant_interaction import (
    PreparedAssistantInteraction,
)
from app.services.candidate_workspace_turn.edit_conflict import check_participant_edits
from app.services.assistant_file_reads import check_write_reads
from app.services.candidate_workspace_turn.errors import (
    CandidateWorkspaceAssistantTurnError,
    _RecordedCandidateWorkspaceAssistantTurnError,
)
from app.services.candidate_workspace_turn.events import (
    _append_event,
    _persona_event_fields,
    _reject_append_if_cancelled,
)
from app.services.candidate_workspace_turn.lifecycle import _assistant_tool_invocation_id

MAX_CHANGESET_NOTE_CHARS = 2_000


def _mutation_handlers(
    *,
    append_requested_event: Callable[[dict[str, Any]], None],
    assistant_persona: str | None,
    base_event_payload: dict[str, Any],
    carried_file_reads: list[dict[str, Any]],
    check_cancelled: Callable[[], None],
    link_invocation: Callable[[dict[str, Any]], None],
    positions: dict[str, int],
    prepared: PreparedAssistantInteraction,
    request_message: dict[str, Any],
    request_message_id: str,
    session: Any,
    session_id: UUID,
    terminal_event_id: str,
    tool_event_payload: Callable[[dict[str, Any]], dict[str, Any]],
    turn_id: str,
    user: UserContext,
    visible_tool_names: set[str],
) -> tuple[Callable[..., Any], Callable[..., Any], Callable[..., Any], Callable[..., Any]]:
    def persist_mutation_failure(
        row: dict[str, Any],
        *,
        error_code: str,
    ) -> None:
        fail_changeset_tool_invocation(
            row,
            error_code=error_code,
            turn_persona_payload=_persona_event_fields(session, history_truncated=prepared.history_truncated),
            instruction_length=len(str(request_message["body"])),
            guard=_reject_append_if_cancelled(
                turn_id=turn_id,
                request_message_id=request_message_id,
            ),
        )
        record_assistant_tool_outcome(
            prepared,
            audit_action="assistant_changeset_prepare",
            audit_metadata={
                "outcome": "failed",
                "request_message_id": request_message_id,
                "assistant_turn_id": turn_id,
                "provider_tool_call_id": row["provider_tool_call_id"],
                "error_code": error_code,
            },
        )

    def complete_mutation_compile_error(
        row: dict[str, Any],
        *,
        error_code: str,
        error_detail: str | None = None,
        refusal: dict[str, Any] | None = None,
        tool_result: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        check_cancelled()
        result = tool_result if tool_result is not None else changeset_compile_error_result(
            tool_name=str(row["tool_name"]),
            error_code=error_code,
            error_detail=error_detail,
            generic_v3=assistant_persona == "generic_v3",
        )
        if error_code in ('deck_contract_violation', 'output_contract_violation'):
            rule = (error_detail or '').split(';', 1)[0].strip()
            messages = DECK_REFUSAL_MESSAGES if error_code == "deck_contract_violation" else OUTPUT_REFUSAL_MESSAGES
            result["refusal_message"] = messages.get(
                rule, "The assistant’s change couldn’t be saved. Your files are unchanged. Ask again.",
            )
        if error_code == 'output_contract_violation':
            # rule, element_id, rule_detail, hint and violations: the model fixes every problem in one retry.
            result.update(refusal or {})
        identity = tool_event_payload(row)
        completed_row = complete_tool_invocation(
            str(row["invocation_id"]),
            result=result,
            preceding_events=build_stream_events([
                {
                    "event_type": "assistant_changeset_prepare_requested",
                    "payload": {**identity, "instruction_length": len(str(request_message["body"]))},
                    "producer_event_id": f"assistant-turn-prepare-requested:{turn_id}:{row['step_index']}",
                },
                {
                    "event_type": "assistant_changeset_prepare_failed",
                    "payload": {**identity, "error_code": error_code},
                    "producer_event_id": f"assistant-turn-prepare-failed:{turn_id}:{row['step_index']}",
                },
            ], producer="assistant_changeset"),
        )
        record_assistant_tool_outcome(
            prepared,
            audit_action="assistant_changeset_prepare",
            audit_metadata={
                "outcome": "failed",
                "request_message_id": request_message_id,
                "assistant_turn_id": turn_id,
                "provider_tool_call_id": row["provider_tool_call_id"],
                "error_code": error_code,
            },
        )
        return completed_row

    def execute_mutation_row(
        row: dict[str, Any],
        *,
        provider_text: str | None = None,
        history: tuple[AssistantToolExchange, ...] = (),
    ) -> dict[str, Any]:
        # Compilation, preview and the storage transaction of one change share each output parse.
        with shared_parses():
            return apply_mutation_row(row, history=history, provider_text=provider_text)

    def apply_mutation_row(
        row: dict[str, Any],
        *,
        provider_text: str | None,
        history: tuple[AssistantToolExchange, ...],
    ) -> dict[str, Any]:
        check_cancelled()
        append_requested_event(row)
        arguments = dict(row["arguments"])
        if assistant_persona == "generic_v3":
            # The turn publishes the note after apply. Compilers receive only the change.
            arguments.pop("note", None)
        try:
            compiled = ai_assistant_host.compile_changeset_tool_call(
                session_id=str(session_id),
                tool_name=str(row["tool_name"]),
                arguments=arguments,
            )
        except AssistantChangesetCompileError:
            raise
        except AssistantToolError as exc:
            error_code = (
                str(exc).split(":", 1)[0]
                or "assistant_changeset_prepare_failed"
            )
            persist_mutation_failure(row, error_code=error_code)
            raise _RecordedCandidateWorkspaceAssistantTurnError(
                error_code
            ) from exc
        check_cancelled()
        check_participant_edits(request_message, compiled.operations, positions)
        if assistant_persona == "generic_v3" and row["tool_name"] == "write":
            check_write_reads(compiled.operations, carried_file_reads, history)
        changeset_id = changeset_id_for_invocation(row["invocation_id"])
        note = governed_changeset_note(row, provider_text)
        completed_payload = {
            **base_event_payload,
            **tool_event_payload(row),
            "outcome_kind": "change_set",
            "changeset_id": changeset_id,
        }
        if note is not None and bool(
            prepared.session.policy.get("raw_content_opt_in", False)
        ):
            completed_payload["note"] = note[:MAX_CHANGESET_NOTE_CHARS]
        try:
            complete_changeset_tool_invocation(
                row,
                compiled,
                len(str(request_message["body"])),
                note=note,
                turn_completed_event={
                    "event_type": "assistant_turn_completed",
                    "payload": completed_payload,
                    "producer_event_id": terminal_event_id,
                },
                guard=_reject_append_if_cancelled(
                    turn_id=turn_id,
                    request_message_id=request_message_id,
                ),
            )
        except CandidateWorkspaceToolInvocationError as exc:
            error_code = (
                str(exc).split(":", 1)[0]
                or "assistant_changeset_prepare_failed"
            )
            # A save after compilation can make a valid base stale under the apply lock.
            if error_code in ('deck_contract_violation', 'output_contract_violation', 'stale_base_revision'):
                raise AssistantChangesetCompileError(str(exc)) from exc
            persist_mutation_failure(row, error_code=error_code)
            raise _RecordedCandidateWorkspaceAssistantTurnError(
                error_code
            ) from exc
        try:
            changeset = workspace_service.get_changeset(changeset_id)
        except WorkspaceConflictError as exc:
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            ) from exc
        if (
            str(changeset.get("tenant_id")) != user.tenant_id
            or str(changeset.get("session_id")) != str(session_id)
        ):
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        record_assistant_tool_outcome(
            prepared,
            audit_action="assistant_changeset_prepare",
            audit_metadata={
                "outcome": "prepared",
                "request_message_id": request_message_id,
                "assistant_turn_id": turn_id,
                "provider_tool_call_id": row["provider_tool_call_id"],
                "changeset_id": changeset_id,
                "operation_count": len(changeset.get("operations") or []),
            },
        )
        return {"kind": "change_set", "changeset": changeset}

    def request_mutation_row(
        output: AssistantTurnToolCallProviderOutput,
        *,
        step_index: int,
    ) -> dict[str, Any]:
        provider_tool_payload = {
            **base_event_payload,
            "provider_tool_call_id": output.tool_call_id,
        }
        if (
            output.tool_name not in MUTATION_WORKSPACE_TOOL_NAMES
            or output.tool_name not in visible_tool_names
        ):
            error_code = "assistant_turn_tool_not_allowed"
            record_assistant_tool_outcome(
                prepared,
                audit_action="assistant_workspace_turn",
                audit_metadata={
                    "outcome": "tool_not_allowed",
                    "request_message_id": request_message_id,
                    "assistant_turn_id": turn_id,
                    "error_code": error_code,
                },
            )
            _append_event(
                session_id,
                "assistant_turn_failed",
                {**provider_tool_payload, "error_code": error_code},
                producer_event_id=terminal_event_id,
            )
            raise _RecordedCandidateWorkspaceAssistantTurnError(error_code)
        if assistant_persona != "generic_v3":
            candidate_visible_arguments = dict(output.arguments)
            if output.tool_name == "write":
                candidate_visible_arguments.pop("note", None)
            candidate_visible_tool_output = _sanitize_candidate_output(
                json.dumps(
                    {
                        "tool_name": output.tool_name,
                        "arguments": candidate_visible_arguments,
                    },
                    sort_keys=True,
                    default=str,
                )
            )
            if _output_violates_candidate_policy(
                candidate_visible_tool_output,
                mode=prepared.reply.mode,
            ):
                error_code = "assistant_output_policy_violation"
                blocked_outcome = govern_assistant_text(
                    candidate_visible_tool_output,
                    mode=prepared.reply.mode, assistant_persona=assistant_persona,
                )
                record_assistant_text_outcome(prepared, blocked_outcome)
                _append_event(
                    session_id,
                    "assistant_turn_failed",
                    {**provider_tool_payload, "error_code": error_code},
                    producer_event_id=terminal_event_id,
                )
                raise _RecordedCandidateWorkspaceAssistantTurnError(error_code)
        row = request_tool_invocation(
            invocation_id=_assistant_tool_invocation_id(turn_id, step_index),
            tenant_id=user.tenant_id,
            session_id=str(session_id),
            assistant_turn_id=turn_id,
            request_message_id=request_message_id,
            step_index=step_index,
            provider_tool_call_id=output.tool_call_id,
            tool_name=output.tool_name,
            arguments=output.arguments,
            guard=_reject_append_if_cancelled(
                turn_id=turn_id, request_message_id=request_message_id,
            ),
        )
        link_invocation(row)
        return row

    def governed_changeset_note(
        row: dict[str, Any],
        provider_text: str | None,
    ) -> str | None:
        arguments = row.get("arguments")
        accepts_note = assistant_persona == "generic_v3" or row["tool_name"] == "write"
        argument_note = arguments.get("note") if accepts_note and isinstance(arguments, dict) else None
        note_source = (
            argument_note
            if (
                isinstance(argument_note, str)
                and argument_note.strip()
                and len(argument_note) <= MAX_CHANGESET_NOTE_CHARS
            )
            else provider_text
        )
        if not isinstance(note_source, str) or not note_source.strip():
            return None
        outcome = govern_assistant_text(
            note_source,
            mode=prepared.reply.mode, assistant_persona=assistant_persona,
        )
        record_assistant_text_outcome(
            prepared,
            outcome,
            persist_workspace_message=False,
        )
        if not outcome.response.allowed:
            return None
        note = str(outcome.response.response or "").strip()
        return note or None

    return persist_mutation_failure, complete_mutation_compile_error, execute_mutation_row, request_mutation_row
