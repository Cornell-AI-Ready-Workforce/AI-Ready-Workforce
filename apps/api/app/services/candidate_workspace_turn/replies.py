from __future__ import annotations

from app.providers.workspace_turn_cancellation import observe_turn_cancellation

from dataclasses import replace
from typing import Any, Callable
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError

from app.core.database_errors import database_failure
from app.providers.contracts import (
    AssistantToolExchange,
    AssistantTurnTextProviderOutput,
    AssistantTurnToolCallProviderOutput,
    QuickRetryPolicy,
)
from app.services.assistant import (
    govern_assistant_text,
)
from app.services.assistant_interaction import (
    AssistantTurnCompletion,
    record_assistant_text_outcome,
    record_assistant_tool_outcome,
)
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_tool_registry import (
    MUTATION_WORKSPACE_TOOL_NAMES,
)
from app.services.assistant_interaction import (
    PreparedAssistantInteraction,
)
from app.services.candidate_workspace_turn.errors import (
    CandidateWorkspaceAssistantTurnError,
    _AssistantTurnCancelled,
    _RecordedCandidateWorkspaceAssistantTurnError,
)
from app.services.candidate_workspace_turn.events import _reject_append_if_cancelled
from app.services.candidate_workspace_turn.interaction_tools import _normalize_question_arguments
from app.services.candidate_workspace_turn.prompt import _assistant_word_count, _AssistantChatBudget
from app.services.candidate_workspace_turn.turn_progress_store import TurnProgressSink

TRUNCATED_RESPONSE_MARKER = "[Response truncated — ask me to continue.]"


def _question_finalizer(
    *,
    append_turn_terminal: Callable[..., dict[str, Any] | None],
    assistant_persona: str | None,
    base_event_payload: dict[str, Any],
    check_cancelled: Callable[[], None],
    prepared: PreparedAssistantInteraction,
    request_message_id: str,
    session_id: UUID,
    terminal_event_id: str,
    turn_id: str,
) -> Callable[..., Any]:
    def finalize_question(row: dict[str, Any]) -> dict[str, Any]:
        check_cancelled()
        question = _normalize_question_arguments(dict(row["arguments"]))
        if row.get("status") != "completed" or row.get("result") != question:
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        metadata = {
            "assistant_turn_id": turn_id,
            "request_message_id": request_message_id,
            "interaction_type": "question",
            "assistant_tool_invocation_id": row["invocation_id"],
            "provider_tool_call_id": row["provider_tool_call_id"],
            "question": question,
        }
        existing_messages = [
            message
            for message in workspace_service.list_messages(str(session_id))
            if message.get("role") == "assistant"
            and isinstance(message.get("metadata"), dict)
            and message["metadata"].get("assistant_turn_id") == turn_id
        ]
        if len(existing_messages) > 1:
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        if existing_messages:
            message = existing_messages[0]
            if (
                message.get("body") != question["prompt"]
                or message.get("metadata") != metadata
            ):
                raise CandidateWorkspaceAssistantTurnError(
                    "assistant_turn_state_malformed"
                )
            cancelled = append_turn_terminal(
                "assistant_turn_completed",
                {
                    **base_event_payload,
                    "provider_tool_call_id": row["provider_tool_call_id"],
                    "outcome_kind": "assistant_message",
                    "assistant_message_id": message["message_id"],
                },
            )
            if cancelled is not None:
                return cancelled
            return {"kind": "assistant_message", "message": message}
        outcome = govern_assistant_text(
            str(question["prompt"]),
            mode=prepared.reply.mode, assistant_persona=assistant_persona,
        )
        if not outcome.response.allowed:
            record_assistant_text_outcome(
                prepared,
                outcome,
                workspace_message_metadata=metadata,
            )
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_output_policy_violation"
            )
        message = record_assistant_text_outcome(
            prepared,
            outcome,
            workspace_message_metadata=metadata,
            turn_completion=AssistantTurnCompletion(
                terminal_payload={
                    **base_event_payload,
                    "provider_tool_call_id": row["provider_tool_call_id"],
                    "outcome_kind": "assistant_message",
                },
                terminal_producer_event_id=terminal_event_id,
                guard=_reject_append_if_cancelled(
                    turn_id=turn_id,
                    request_message_id=request_message_id,
                ),
            ),
        )
        if message is None:
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_provider_output_invalid"
            )
        return {"kind": "assistant_message", "message": message}

    return finalize_question


def _finalize_text_reply(
    *,
    output: Any,
    visible_tool_names: set[str],
    base_event_payload: dict[str, Any],
    prepared: PreparedAssistantInteraction,
    request_message_id: str,
    turn_id: str,
    append_turn_terminal: Callable[..., dict[str, Any] | None],
    tool_history: list[AssistantToolExchange],
    check_cancelled: Callable[[], None],
    prompt: str,
    tool_definitions: Any,
    step_context: Any,
    remaining_seconds: Callable[[], float],
    log_turn_error: Callable[[str, Exception], None],
    cancelled_result: dict[str, Any],
    assistant_persona: str | None,
    response_budget: _AssistantChatBudget,
    terminal_event_id: str,
) -> dict[str, Any]:
    if isinstance(output, AssistantTurnToolCallProviderOutput):
        provider_tool_payload = {
            **base_event_payload,
            "provider_tool_call_id": output.tool_call_id,
        }
        if output.tool_name not in MUTATION_WORKSPACE_TOOL_NAMES or output.tool_name not in visible_tool_names:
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
            cancelled = append_turn_terminal(
                "assistant_turn_failed",
                {**provider_tool_payload, "error_code": error_code},
            )
            if cancelled is not None:
                return cancelled
            raise CandidateWorkspaceAssistantTurnError(error_code)

    if not isinstance(output, AssistantTurnTextProviderOutput):
        error_code = "assistant_turn_provider_output_invalid"
        record_assistant_tool_outcome(
            prepared,
            audit_action="assistant_workspace_turn",
            audit_metadata={
                "outcome": "invalid_provider_output",
                "request_message_id": request_message_id,
                "assistant_turn_id": turn_id,
                "error_code": error_code,
            },
        )
        cancelled = append_turn_terminal(
            "assistant_turn_failed",
            {**base_event_payload, "error_code": error_code},
        )
        if cancelled is not None:
            return cancelled
        raise CandidateWorkspaceAssistantTurnError(error_code)

    refusal = next(
        (
            exchange.output["refusal_message"]
            for exchange in reversed(tool_history)
            if exchange.output.get("error_code") in {"deck_contract_violation", "output_contract_violation"}
            and exchange.output.get("refusal_message")
        ),
        None,
    )
    if refusal is not None:
        output = replace(output, content=refusal, finish_reason="stop")

    if output.finish_reason == "length":
        try:
            check_cancelled()
            with observe_turn_cancellation(check_cancelled):
                continuation = prepared.reply.provider.workspace_turn(
                    prompt,
                    tools=tool_definitions,
                    tool_history=tuple(tool_history),
                    continuation_from=output.content,
                    context=step_context,
                    retry_policy=QuickRetryPolicy(remaining_seconds=remaining_seconds),
                    progress=TurnProgressSink(step_context),
                    **(
                        {"system_message": prepared.reply.system_message}
                        if prepared.reply.system_message is not None
                        else {}
                    ),
                )
        except _RecordedCandidateWorkspaceAssistantTurnError:
            raise
        except Exception as exc:
            error_code = "assistant_turn_provider_unavailable"
            log_turn_error("candidate workspace assistant continuation provider call failed", exc)
            try:
                try:
                    check_cancelled()
                except _AssistantTurnCancelled:
                    return cancelled_result
                except SQLAlchemyError as cancel_exc:
                    log_turn_error("candidate workspace assistant cancel check failed", cancel_exc)
                record_assistant_tool_outcome(
                    prepared,
                    audit_action="assistant_workspace_turn",
                    audit_metadata={
                        "outcome": "provider_failed",
                        "request_message_id": request_message_id,
                        "assistant_turn_id": turn_id,
                        "error_code": error_code,
                    },
                )
                cancelled = append_turn_terminal(
                    "assistant_turn_failed",
                    {**base_event_payload, "error_code": error_code},
                )
                if cancelled is not None:
                    return cancelled
            except CandidateWorkspaceAssistantTurnError:
                raise
            except Exception as failure_exc:
                log_turn_error("candidate workspace assistant failure recording failed", failure_exc)
            if database_failure(exc) is not None:
                raise exc
            raise CandidateWorkspaceAssistantTurnError(error_code) from exc
        if not isinstance(continuation, AssistantTurnTextProviderOutput):
            error_code = "assistant_turn_provider_output_invalid"
            cancelled = append_turn_terminal(
                "assistant_turn_failed",
                {**base_event_payload, "error_code": error_code},
            )
            if cancelled is not None:
                return cancelled
            raise CandidateWorkspaceAssistantTurnError(error_code)
        continued_content = output.content + continuation.content
        if continuation.finish_reason == "length":
            continued_content = f"{continued_content}\n{TRUNCATED_RESPONSE_MARKER}"
        output = AssistantTurnTextProviderOutput(
            kind="assistant_message",
            content=continued_content,
            model=continuation.model,
            provider=continuation.provider,
            latency_ms=output.latency_ms + continuation.latency_ms,
            finish_reason=continuation.finish_reason,
        )

    try:
        check_cancelled()
    except _AssistantTurnCancelled:
        return cancelled_result
    outcome = govern_assistant_text(output.content, mode=prepared.reply.mode, assistant_persona=assistant_persona)
    # Re-check after governance and before persisting the reply so a cancel
    # that landed during this final stretch discards the reply instead of
    # persisting it.
    try:
        check_cancelled()
    except _AssistantTurnCancelled:
        return cancelled_result
    response_word_count = _assistant_word_count(output.content)
    try:
        message = record_assistant_text_outcome(
            prepared,
            outcome,
            workspace_message_metadata={
                "assistant_turn_id": turn_id,
                "request_message_id": request_message_id,
                "provider": output.provider,
                "model": output.model,
                "response_class": response_budget.request_class,
                "response_word_budget": response_budget.max_words,
                "response_word_count": response_word_count,
            },
            turn_completion=AssistantTurnCompletion(
                terminal_payload={
                    **base_event_payload,
                    "outcome_kind": "assistant_message",
                    "response_class": response_budget.request_class,
                    "response_word_budget": response_budget.max_words,
                    "response_word_count": response_word_count,
                },
                terminal_producer_event_id=terminal_event_id,
                guard=_reject_append_if_cancelled(
                    turn_id=turn_id,
                    request_message_id=request_message_id,
                ),
            ),
        )
    except _AssistantTurnCancelled:
        return cancelled_result
    if not outcome.response.allowed:
        error_code = "assistant_output_policy_violation"
        cancelled = append_turn_terminal(
            "assistant_turn_failed",
            {**base_event_payload, "error_code": error_code},
        )
        if cancelled is not None:
            return cancelled
        raise CandidateWorkspaceAssistantTurnError(error_code)
    if message is None:
        error_code = "assistant_turn_provider_output_invalid"
        cancelled = append_turn_terminal(
            "assistant_turn_failed",
            {**base_event_payload, "error_code": error_code},
        )
        if cancelled is not None:
            return cancelled
        raise CandidateWorkspaceAssistantTurnError(error_code)
    return {"kind": "assistant_message", "message": message}
