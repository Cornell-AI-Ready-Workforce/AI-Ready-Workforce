from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Callable
from uuid import UUID

from app.core.security import UserContext
from app.providers.contracts import (
    AssistantToolExchange,
    AssistantTurnToolCallProviderOutput,
    QuickRetryPolicy,
)
from app.services.ai_assistant_tools import (
    AssistantChangesetCompileError,
    ai_assistant_host,
)
from app.services.assistant_file_reads import list_prior_read_results, stale_read_context
from app.services.assistant_source_pack_reads import preload_attempt_source_pack_reads
from app.services.workspace_source_attachments import attached_source_ids
from app.content.candidate_workspace_identity import canonical_tool_result
from app.content.formats.refusals import output_refusal_fields
from app.services.candidate_workspace_tool_invocations import (
    invocation_exchange,
    list_turn_invocations,
    request_tool_invocation,
)
from app.services.candidate_workspace_tool_registry import (
    CONTINUATION_WORKSPACE_TOOL_NAMES,
    MUTATION_WORKSPACE_TOOL_NAMES,
    UnsupportedCandidateWorkspaceToolModelError,
    tool_definitions_for_provider,
)
from app.db.llm_call_records import link_llm_call_tool_invocation
from app.services.assistant_context import render_visible_workspace_manifest
from app.services.assistant_interaction import PreparedAssistantInteraction, with_open_file
from app.services.candidate_workspace_turn.errors import (
    CandidateWorkspaceAssistantTurnError,
    _RecordedCandidateWorkspaceAssistantTurnError,
)
from app.services.candidate_workspace_turn.events import _append_event, _reject_append_if_cancelled
from app.services.candidate_workspace_turn.interaction_tools import _successful_question
from app.services.candidate_workspace_turn.lifecycle import _assistant_tool_invocation_id
from app.services.candidate_workspace_turn.mutations import _mutation_handlers
from app.services.candidate_workspace_turn.prompt import (
    _assistant_chat_budget,
    _AssistantChatBudget,
    _render_prompt,
    _visible_workspace_manifest,
)
from app.services.candidate_workspace_turn.replies import _question_finalizer
from app.services.candidate_workspace_turn.resume import _AssistantTurnResumeState
from app.services.candidate_workspace_turn.tools import _requested_row_executor
from app.services.candidate_workspace_turn.turn_progress_store import TurnProgressSink
from app.providers.workspace_turn_cancellation import observe_turn_cancellation

# Runaway-loop bound, not a work budget: the assistant legitimately reads
# every workspace file before drafting (the pilot package carries 10+), and
# the repeated-tool-call guard separately blocks true loops. 8 killed
# productive turns mid-read on candidate surfaces.
MAX_ASSISTANT_TOOL_STEPS = 24


@dataclass(frozen=True)
class _AssistantTurnModelResult:
    output: Any
    visible_tool_names: set[str]
    tool_history: list[AssistantToolExchange]
    prompt: str
    tool_definitions: Any
    step_context: Any
    response_budget: _AssistantChatBudget


def _run_tool_steps(
    *,
    session_id: UUID,
    user: UserContext,
    turn_id: str,
    request_message_id: str,
    prepared: PreparedAssistantInteraction,
    assistant_persona: str | None,
    request_message: dict[str, Any],
    positions: dict[str, int],
    resume_state: _AssistantTurnResumeState | None,
    check_cancelled: Callable[[], None],
    append_turn_terminal: Callable[..., dict[str, Any] | None],
    base_event_payload: dict[str, Any],
    terminal_event_id: str,
    session: Any,
    remaining_seconds: Callable[[], float],
) -> dict[str, Any] | _AssistantTurnModelResult:
    # Immediate policy replies never enter this loop.
    llm_context = prepared.reply.llm_context
    assert prepared.reply.provider is not None and prepared.reply.prompt is not None and llm_context is not None
    try:
        tool_definitions = tool_definitions_for_provider(
            prepared.reply.provider, assistant_persona=assistant_persona,
        )
    except UnsupportedCandidateWorkspaceToolModelError as exc:
        raise CandidateWorkspaceAssistantTurnError(str(exc)) from exc
    visible_tool_names = {definition.name for definition in tool_definitions}
    visible_workspace = ai_assistant_host.handle_tool_call(
        session_id=str(session_id),
        tool_name="read_visible_context",
        arguments={},
    )
    attached = attached_source_ids(str(session_id), request_message_id)
    visible_workspace_manifest = _visible_workspace_manifest(visible_workspace, attached)
    artifacts = visible_workspace["artifacts"]
    preloaded_source_pack_reads = preload_attempt_source_pack_reads(session.instrument_snapshot, artifacts, attached)
    workspace_context = None
    if assistant_persona == "generic_v3":
        workspace_context = with_open_file(
            render_visible_workspace_manifest(artifacts, assistant_persona=assistant_persona),
            artifacts, request_message.get("metadata"), attached, generic_v3=True,
        )
    # An earlier read of a source that is not attached now is not carried into this turn.
    not_carried_ids = frozenset(str(artifact["artifact_id"])
        for artifact in visible_workspace_manifest["artifacts"] if artifact.get("attached") is False)
    carried_file_reads = list_prior_read_results(
        tenant_id=user.tenant_id,
        session_id=str(session_id),
        exclude_assistant_turn_id=turn_id,
        visible_artifacts=artifacts,
        exclude_artifact_ids=not_carried_ids,
        preloaded_reads=preloaded_source_pack_reads,
    )
    prompt = _render_prompt(
        governed_prompt=prepared.reply.prompt,
        visible_workspace=visible_workspace_manifest,
        shell_available="shell" in visible_tool_names,
        candidate_request=prepared.message if assistant_persona == "generic_v3" else str(request_message["body"]),
        workspace_context=workspace_context,
        conversation=prepared.reply.conversation,
        carried_file_reads=carried_file_reads,
        preloaded_source_pack_reads=preloaded_source_pack_reads,
        assistant_persona=assistant_persona,
    )
    response_budget = _assistant_chat_budget(str(request_message["body"]), assistant_persona=assistant_persona)

    def link_invocation(row: dict[str, Any]) -> None:
        link_llm_call_tool_invocation(replace(
            llm_context,
            assistant_turn_id=turn_id,
            request_message_id=request_message_id,
            step_index=row["step_index"],
            tool_invocation_id=row["invocation_id"],
        ))

    tool_history = list(resume_state.tool_history if resume_state is not None else ())
    provider_tool_call_ids = {exchange.tool_call_id for exchange in tool_history}
    invocation_rows = (
        list_turn_invocations(
            tenant_id=user.tenant_id,
            session_id=str(session_id),
            assistant_turn_id=turn_id,
            request_message_id=request_message_id,
        )
        if resume_state is not None
        else []
    )

    def tool_event_payload(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "actor_type": "assistant",
            "assistant_turn_id": turn_id,
            "request_message_id": request_message_id,
            "assistant_tool_invocation_id": row["invocation_id"],
            "provider_tool_call_id": row["provider_tool_call_id"],
            "step_index": row["step_index"],
            "tool_name": row["tool_name"],
        }

    def append_requested_event(row: dict[str, Any]) -> None:
        _append_event(
            session_id,
            "assistant_workspace_tool_requested",
            tool_event_payload(row),
            producer_event_id=(
                "assistant-turn-tool-requested:"
                f"{turn_id}:{row['step_index']}"
            ),
        )

    def append_completed_event(row: dict[str, Any]) -> None:
        result_json = canonical_tool_result(row["result"])
        _append_event(
            session_id,
            "assistant_workspace_tool_completed",
            {
                **tool_event_payload(row),
                "result_bytes": len(result_json.encode("utf-8")),
                "result_sha256": row["result_sha256"],
            },
            producer_event_id=(
                "assistant-turn-tool-completed:"
                f"{turn_id}:{row['step_index']}"
            ),
        )

    finalize_question = _question_finalizer(
        append_turn_terminal=append_turn_terminal,
        assistant_persona=assistant_persona,
        base_event_payload=base_event_payload,
        check_cancelled=check_cancelled,
        prepared=prepared,
        request_message_id=request_message_id,
        session_id=session_id,
        terminal_event_id=terminal_event_id,
        turn_id=turn_id,
    )

    (persist_mutation_failure, complete_mutation_compile_error, execute_mutation_row, request_mutation_row) = (
        _mutation_handlers(
            carried_file_reads=carried_file_reads,
            append_requested_event=append_requested_event,
            assistant_persona=assistant_persona,
            base_event_payload=base_event_payload,
            check_cancelled=check_cancelled,
            link_invocation=link_invocation,
            positions=positions,
            prepared=prepared,
            request_message=request_message,
            request_message_id=request_message_id,
            session=session,
            session_id=session_id,
            terminal_event_id=terminal_event_id,
            tool_event_payload=tool_event_payload,
            turn_id=turn_id,
            user=user,
            visible_tool_names=visible_tool_names,
        )
    )

    execute_requested_row = _requested_row_executor(
        append_requested_event=append_requested_event,
        assistant_persona=assistant_persona,
        attached_source_ids=attached,
        check_cancelled=check_cancelled,
        execute_mutation_row=execute_mutation_row,
        prepared=prepared,
        session_id=session_id,
    )

    # Repair a crash between durable invocation creation and call linkage.
    for invocation_row in invocation_rows:
        link_invocation(invocation_row)
    for completed_row in invocation_rows[: len(tool_history)]:
        append_requested_event(completed_row)
        append_completed_event(completed_row)

    if tool_history and _successful_question(invocation_rows[len(tool_history) - 1]):
        return finalize_question(invocation_rows[len(tool_history) - 1])

    def attempt_mutation(
        row: dict[str, Any], *, history: tuple[AssistantToolExchange, ...],
        provider_text: str | None = None, truncated: bool = False,
    ) -> dict[str, Any] | None:
        # A reread, resumed worker or second tool choice cannot undo the first refusal.
        conflict = next((
            exchange.output for exchange in tool_history
            if exchange.tool_name in MUTATION_WORKSPACE_TOOL_NAMES
            and exchange.output.get("error_code") == "saved_edit_conflict"
        ), None)
        if conflict is not None:
            append_requested_event(row)
            completed = complete_mutation_compile_error(row, error_code=conflict["error_code"], tool_result=conflict)
        elif truncated:
            error_code = "assistant_changeset_prepare_failed"
            append_requested_event(row)
            persist_mutation_failure(row, error_code=error_code)
            raise _RecordedCandidateWorkspaceAssistantTurnError(error_code)
        else:
            try:
                return execute_mutation_row(row, history=history, provider_text=provider_text)
            except AssistantChangesetCompileError as exc:
                error_code, _, error_detail = str(exc).partition(":")
                completed = complete_mutation_compile_error(
                    row,
                    error_code=error_code or "assistant_changeset_prepare_failed",
                    error_detail=error_detail or None,
                    refusal=output_refusal_fields(exc),
                    tool_result=exc.result,
                )
        exchange = invocation_exchange(completed)
        tool_history.append(exchange)
        provider_tool_call_ids.add(exchange.tool_call_id)
        return None

    if resume_state is not None and resume_state.pending_invocation is not None:
        if resume_state.pending_invocation.get("tool_name") not in visible_tool_names:
            raise CandidateWorkspaceAssistantTurnError("assistant_turn_state_malformed")
        if resume_state.pending_invocation.get("tool_name") in MUTATION_WORKSPACE_TOOL_NAMES:
            result = attempt_mutation(resume_state.pending_invocation, history=tuple(tool_history))
            if result is not None:
                return result
        else:
            completed_row = execute_requested_row(resume_state.pending_invocation)
            if _successful_question(completed_row):
                return finalize_question(completed_row)
            exchange = invocation_exchange(completed_row)
            tool_history.append(exchange)
            provider_tool_call_ids.add(exchange.tool_call_id)

    for step_index in range(
        len(tool_history),
        MAX_ASSISTANT_TOOL_STEPS,
    ):
        check_cancelled()
        step_context = replace(
            llm_context,
            assistant_turn_id=turn_id,
            request_message_id=request_message_id,
            step_index=step_index,
        )
        history = stale_read_context(
            request_message, positions, tuple(tool_history), generic_v3=assistant_persona == "generic_v3",
        )
        with observe_turn_cancellation(check_cancelled):
            output = prepared.reply.provider.workspace_turn(
                prompt,
                tools=tool_definitions,
                tool_history=history,
                context=step_context,
                retry_policy=QuickRetryPolicy(remaining_seconds=remaining_seconds),
                progress=TurnProgressSink(step_context),
                **({"system_message": prepared.reply.system_message} if prepared.reply.system_message is not None else {}),
            )
        check_cancelled()
        if (
            isinstance(output, AssistantTurnToolCallProviderOutput)
            and output.tool_name in MUTATION_WORKSPACE_TOOL_NAMES
        ):
            if output.tool_call_id in provider_tool_call_ids:
                raise CandidateWorkspaceAssistantTurnError("assistant_turn_repeated_tool_call")
            provider_tool_call_ids.add(output.tool_call_id)
            invocation_row = request_mutation_row(
                output,
                step_index=step_index,
            )
            result = attempt_mutation(
                invocation_row, history=history, provider_text=output.text, truncated=output.finish_reason == "length",
            )
            if result is not None:
                return result
            continue
        if not isinstance(
            output, AssistantTurnToolCallProviderOutput
        ) or output.tool_name not in CONTINUATION_WORKSPACE_TOOL_NAMES | {"question"}:
            break
        if output.tool_call_id in provider_tool_call_ids:
            raise CandidateWorkspaceAssistantTurnError("assistant_turn_repeated_tool_call")
        provider_tool_call_ids.add(output.tool_call_id)
        invocation_id = _assistant_tool_invocation_id(turn_id, step_index)
        invocation_row = request_tool_invocation(
            invocation_id=invocation_id,
            tenant_id=user.tenant_id,
            session_id=str(session_id),
            assistant_turn_id=turn_id,
            request_message_id=request_message_id,
            step_index=step_index,
            provider_tool_call_id=output.tool_call_id,
            tool_name=output.tool_name,
            arguments=output.arguments,
            guard=_reject_append_if_cancelled(
                turn_id=turn_id,
                request_message_id=request_message_id,
            ),
        )
        link_invocation(invocation_row)
        completed_row = execute_requested_row(invocation_row)
        if _successful_question(completed_row):
            return finalize_question(completed_row)
        tool_history.append(invocation_exchange(completed_row))
    else:
        raise CandidateWorkspaceAssistantTurnError("assistant_turn_tool_step_limit_exceeded")
    return _AssistantTurnModelResult(
        output=output,
        visible_tool_names=visible_tool_names,
        tool_history=tool_history,
        prompt=prompt,
        tool_definitions=tool_definitions,
        step_context=step_context,
        response_budget=response_budget,
    )
