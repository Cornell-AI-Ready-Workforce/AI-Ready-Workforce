from __future__ import annotations

from typing import Any
from app.services.candidate_workspace_turn.errors import CandidateWorkspaceAssistantTurnError

_RECOVERABLE_INTERACTION_TOOL_ERROR_MESSAGES = {
    "assistant_question_invalid": "The question call did not apply. Send only prompt, options and allow_free_text: a prompt with text, two or three options, and allow_free_text as true or false. Each option has a unique id with text and a label with text, and may have a description with text. Add no other keys.",
}


def _interaction_tool_error_result(tool_name: str, error_code: str) -> dict[str, Any] | None:
    if tool_name != "question" or error_code != "assistant_question_invalid":
        return None
    return {"ok": False, "error_code": error_code, "message": _RECOVERABLE_INTERACTION_TOOL_ERROR_MESSAGES[error_code]}


def _successful_question(row: dict[str, Any]) -> bool:
    return row.get("tool_name") == "question" and isinstance(row.get("result"), dict) and row["result"].get("ok") is not False


def _nonempty_tool_text(value: Any, *, error_code: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CandidateWorkspaceAssistantTurnError(error_code)
    return value.strip()


def _normalize_question_arguments(arguments: dict[str, Any]) -> dict[str, Any]:
    if set(arguments) != {"prompt", "options", "allow_free_text"}:
        raise CandidateWorkspaceAssistantTurnError("assistant_question_invalid")
    prompt = _nonempty_tool_text(
        arguments.get("prompt"),
        error_code="assistant_question_invalid",
    )
    options = arguments.get("options")
    allow_free_text = arguments.get("allow_free_text")
    if (
        not isinstance(options, list)
        or not 2 <= len(options) <= 3
        or type(allow_free_text) is not bool
    ):
        raise CandidateWorkspaceAssistantTurnError("assistant_question_invalid")
    normalized_options: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    for option in options:
        if (
            not isinstance(option, dict)
            or not {"id", "label"} <= set(option)
            or not set(option) <= {"id", "label", "description"}
        ):
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_question_invalid"
            )
        option_id = _nonempty_tool_text(
            option.get("id"),
            error_code="assistant_question_invalid",
        )
        label = _nonempty_tool_text(
            option.get("label"),
            error_code="assistant_question_invalid",
        )
        if option_id in seen_ids:
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_question_invalid"
            )
        seen_ids.add(option_id)
        normalized_option = {"id": option_id, "label": label}
        if "description" in option:
            normalized_option["description"] = _nonempty_tool_text(
                option.get("description"),
                error_code="assistant_question_invalid",
            )
        normalized_options.append(normalized_option)
    return {
        "prompt": prompt,
        "options": normalized_options,
        "allow_free_text": allow_free_text,
    }
