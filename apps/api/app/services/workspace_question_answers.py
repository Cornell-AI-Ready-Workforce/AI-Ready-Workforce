"""Validation of a participant's answer to an Assistant question (split from candidate_workspace.py)."""

from __future__ import annotations

from typing import Any

from app.core.workspace_errors import WorkspaceConflictError
from app.repositories.store import store


def validate_question_answer(
    *,
    session_id: str,
    tenant_id: str,
    role: str,
    body: str,
    metadata: dict[str, Any],
) -> None:
    expected_keys = {
        "interaction_type",
        "question_message_id",
        "selected_option_id",
        "free_text",
    }
    allowed_keys = expected_keys | {"open_artifact_path", "attached_artifact_ids"}
    open_artifact_path = metadata.get("open_artifact_path")
    question_message_id = metadata.get("question_message_id")
    selected_option_id = metadata.get("selected_option_id")
    free_text = metadata.get("free_text")
    selected = (
        selected_option_id
        if isinstance(selected_option_id, str) and selected_option_id.strip()
        else None
    )
    custom_answer = free_text if isinstance(free_text, str) and free_text.strip() else None
    if (
        role != "candidate"
        or not expected_keys.issubset(metadata)
        or not set(metadata).issubset(allowed_keys)
        or (
            "open_artifact_path" in metadata
            and (
                not isinstance(open_artifact_path, str)
                or not open_artifact_path.strip()
            )
        )
        or not isinstance(question_message_id, str)
        or not question_message_id.strip()
        or (selected is None) == (custom_answer is None)
        or (selected_option_id is not None and not isinstance(selected_option_id, str))
        or (free_text is not None and not isinstance(free_text, str))
    ):
        raise WorkspaceConflictError("assistant_question_answer_invalid")

    question_message = store.candidate_workspace_messages.get(question_message_id)
    question_metadata = (
        question_message.get("metadata")
        if isinstance(question_message, dict)
        and isinstance(question_message.get("metadata"), dict)
        else None
    )
    question = (
        question_metadata.get("question")
        if isinstance(question_metadata, dict)
        and isinstance(question_metadata.get("question"), dict)
        else None
    )
    options = question.get("options") if isinstance(question, dict) else None
    allow_free_text = question.get("allow_free_text") if isinstance(question, dict) else None
    prompt = question.get("prompt") if isinstance(question, dict) else None
    if (
        not isinstance(question_message, dict)
        or str(question_message.get("tenant_id")) != tenant_id
        or str(question_message.get("session_id")) != str(session_id)
        or question_message.get("role") != "assistant"
        or question_message.get("created_by_actor") != "assistant"
        or not isinstance(question_metadata, dict)
        or question_metadata.get("interaction_type") != "question"
        or not isinstance(prompt, str)
        or prompt != question_message.get("body")
        or not isinstance(options, list)
        or not 2 <= len(options) <= 3
        or type(allow_free_text) is not bool
    ):
        raise WorkspaceConflictError("assistant_question_answer_invalid")

    option_labels: dict[str, str] = {}
    for option in options:
        option_id = option.get("id") if isinstance(option, dict) else None
        label = option.get("label") if isinstance(option, dict) else None
        if (
            not isinstance(option_id, str)
            or not option_id.strip()
            or option_id in option_labels
            or not isinstance(label, str)
            or not label.strip()
        ):
            raise WorkspaceConflictError("assistant_question_answer_invalid")
        option_labels[option_id] = label

    if selected is not None:
        if selected not in option_labels or body.strip() != option_labels[selected]:
            raise WorkspaceConflictError("assistant_question_answer_invalid")
    elif not allow_free_text or body != custom_answer:
        raise WorkspaceConflictError("assistant_question_answer_invalid")
