from __future__ import annotations

import json
from typing import Any, Callable
from uuid import UUID

from app.services.ai_assistant_tools import (
    AssistantToolError,
    ai_assistant_host,
)
from app.services.assistant_read_truncation import MAX_ASSISTANT_READ_RESULT_BYTES, MAX_ASSISTANT_TOOL_RESULT_BYTES
from app.services.assistant import (
    govern_assistant_text,
    _output_violates_candidate_policy,
    _sanitize_candidate_output,
)
from app.services.assistant_interaction import (
    record_assistant_text_outcome,
)
from app.content.candidate_workspace_identity import canonical_tool_result
from app.services.candidate_workspace_tool_invocations import (
    CandidateWorkspaceToolInvocationError,
    complete_shell_tool_invocation,
    complete_tool_invocation,
    fail_tool_invocation,
)
from app.services.candidate_workspace_tool_registry import (
    MUTATION_WORKSPACE_TOOL_NAMES,
)
from app.services.assistant_interaction import PreparedAssistantInteraction
from app.services.candidate_workspace_turn.errors import CandidateWorkspaceAssistantTurnError
from app.services.candidate_workspace_turn.interaction_tools import (
    _interaction_tool_error_result,
    _normalize_question_arguments,
)

_RECOVERABLE_READ_TOOL_ERROR_MESSAGES = {
    "artifact_selector_invalid": (
        "Send exactly one of artifact_id or path. Copy it from the Visible workspace JSON. "
        "A path has 1 to 256 characters, no leading slash and no '..' part."
    ),
    "artifact_not_visible": (
        "No visible file has that artifact_id or path. "
        "Copy one from the Visible workspace JSON and read again."
    ),
    "read_range_invalid": (
        "Send offset as a whole number from 0 to the file size, such as the position in a part's notice. "
        "Send length as a whole number of 4 or more, because one character can take 4 bytes, or leave it out."
    ),
    "glob_pattern_invalid": (
        "Send a pattern of 1 to 256 characters with no leading slash and no '..' part."
    ),
    "grep_query_invalid": "Send a query of 1 to 512 characters that is not only spaces.",
    "grep_path_pattern_invalid": (
        "Send a path_pattern of 1 to 256 characters with no leading slash "
        "and no '..' part, or leave it out."
    ),
    "grep_max_results_invalid": (
        "Send max_results as a whole number from 1 to 100, or leave it out."
    ),
}
SOURCE_NOT_ATTACHED_MESSAGE = (
    "{path} is not attached. Name it, ask the participant to attach it, and answer from the attached sources."
)
_SHELL_COMMAND_INVALID_MESSAGE = (
    "Send a shell command of 1 to 16,384 characters with no NUL character. "
    "Put a document into a workspace file with write or edit."
)


def _requested_row_executor(
    *,
    append_requested_event: Callable[[dict[str, Any]], None],
    assistant_persona: str | None,
    attached_source_ids: frozenset[str],
    check_cancelled: Callable[[], None],
    execute_mutation_row: Callable[..., dict[str, Any]],
    prepared: PreparedAssistantInteraction,
    session_id: UUID,
) -> Callable[..., Any]:
    def execute_requested_row(row: dict[str, Any]) -> dict[str, Any]:
        check_cancelled()
        if row.get("tool_name") in MUTATION_WORKSPACE_TOOL_NAMES:
            return execute_mutation_row(row)
        append_requested_event(row)
        try:
            tool_name = str(row["tool_name"])
            if tool_name == "question":
                try:
                    result = _normalize_question_arguments(dict(row["arguments"]))
                except CandidateWorkspaceAssistantTurnError as exc:
                    error_result = _interaction_tool_error_result(tool_name, str(exc))
                    if error_result is None:
                        raise
                    result = error_result
                if result.get("ok") is not False and assistant_persona != "generic_v3":
                    candidate_visible_question = _sanitize_candidate_output(
                        json.dumps(result, sort_keys=True, default=str)
                    )
                    if _output_violates_candidate_policy(
                        candidate_visible_question,
                        mode=prepared.reply.mode,
                    ):
                        blocked_outcome = govern_assistant_text(
                            candidate_visible_question,
                            mode=prepared.reply.mode, assistant_persona=assistant_persona,
                        )
                        record_assistant_text_outcome(prepared, blocked_outcome)
                        raise CandidateWorkspaceAssistantTurnError(
                            "assistant_output_policy_violation"
                        )
            else:
                try:
                    result = ai_assistant_host.handle_tool_call(
                        session_id=str(session_id),
                        tool_name=tool_name,
                        arguments=dict(row["arguments"]),
                        attached_source_ids=attached_source_ids,
                    )
                except AssistantToolError as exc:
                    error_code, _, detail = str(exc).partition(":")
                    message: str | None = None
                    if tool_name == "shell" and error_code == "shell_command_invalid":
                        message = _SHELL_COMMAND_INVALID_MESSAGE
                    elif tool_name in {"read", "glob", "grep"}:
                        message = (
                            SOURCE_NOT_ATTACHED_MESSAGE.format(path=detail)
                            if error_code == "source_not_attached"
                            else _RECOVERABLE_READ_TOOL_ERROR_MESSAGES.get(error_code)
                        )
                    if message is None:
                        raise
                    result = {"ok": False, "error_code": error_code, "message": message}
                else:
                    if tool_name == "shell":
                        return complete_shell_tool_invocation(row, result)
            result_json = canonical_tool_result(result)
            result_limit = MAX_ASSISTANT_READ_RESULT_BYTES if tool_name == "read" else MAX_ASSISTANT_TOOL_RESULT_BYTES
            if len(result_json.encode("utf-8")) > result_limit:
                raise CandidateWorkspaceAssistantTurnError(
                    "assistant_workspace_tool_result_too_large"
                )
        except (
            AssistantToolError,
            CandidateWorkspaceAssistantTurnError,
            CandidateWorkspaceToolInvocationError,
        ) as exc:
            error_code = (
                str(exc).split(":", 1)[0]
                or "assistant_workspace_tool_failed"
            )
            fail_tool_invocation(
                str(row["invocation_id"]),
                error_code=error_code,
            )
            raise CandidateWorkspaceAssistantTurnError(error_code) from exc
        completed_row = complete_tool_invocation(
            str(row["invocation_id"]),
            result=result,
        )
        return completed_row

    return execute_requested_row
