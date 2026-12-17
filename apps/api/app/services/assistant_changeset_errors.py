"""Model-facing results for change-set tool calls that did not compile."""

from __future__ import annotations

from typing import Any

from app.services.assistant_read_truncation import MAX_ASSISTANT_TOOL_RESULT_BYTES, _fitted_read


_REMOVAL_MESSAGE = (
    "The participant removed text from this part of {path} after they sent this request, so nothing was "
    "saved. participant_text holds the text around the removal as it is now. Leave it as it is. Reply now "
    "without another change call: tell the participant that the request conflicts with their removal, ask "
    "which one to keep, and say that nothing from this request is saved yet."
)

_CHANGESET_COMPILE_ERROR_MESSAGES = {
    "participant_edit_conflict": (
        "The participant edited this part of {path} after they sent this request, so nothing was saved. Their "
        "newer text is in participant_text. Leave it as it is. Reply now without another change call: tell the "
        "participant which newer edit of theirs conflicts with the request, ask which one to keep, and say that "
        "nothing from this request is saved yet."
    ),
    "write_file_no_op": "The write call changed nothing: the content is the same as the current file. If the file already does what the user asked, say so in your reply. Otherwise send the changed content.",
    "stale_base_revision": "The {tool} call did not apply: the revision you sent is not the file's current revision. Use the current revision of the file from Current file reads or a new read, then send the {tool} call again.",
    "base_revision_id_invalid": "The {tool} call did not apply: base_revision_id must be a revision id with text. Send the revision id of the file from Current file reads or your latest read.",
    "output_contract_violation": "The {tool} call did not apply: it breaks the output HTML contract. rule, element_id, rule_detail and hint describe the first problem; violations lists up to 10 more. Fix every problem, then send the {tool} call again.",
}


def participant_edit_conflict_result(path: str, text: str, *, removal: bool) -> dict[str, Any]:
    code = "participant_edit_conflict"
    template = _REMOVAL_MESSAGE if removal else _CHANGESET_COMPILE_ERROR_MESSAGES[code]
    result: dict[str, Any] = {
        "ok": False, "error_code": code, "path": path, "message": template.format(path=path),
    }
    # Account for the longer field name when using the read tool's UTF-8 cut marker.
    fitted = _fitted_read(
        result, text, total_bytes=len(text.encode()), offset=0, paged=True,
        budget=MAX_ASSISTANT_TOOL_RESULT_BYTES - (len("participant_text") - len("content")),
    )
    assert fitted is not None
    return {**result, "participant_text": fitted["content"]}


def changeset_compile_error_result(
    *,
    tool_name: str,
    error_code: str,
    error_detail: str | None = None,
) -> dict[str, Any]:
    detail = f" {error_detail}" if error_detail else ""
    return {
        "ok": False,
        "error_code": error_code,
        "message": _CHANGESET_COMPILE_ERROR_MESSAGES[error_code].format(tool=tool_name) if error_code in _CHANGESET_COMPILE_ERROR_MESSAGES else (
            f"Correct the {tool_name} call for {error_code}.{detail} Then retry "
            f"the {tool_name} call."
        ),
    }
