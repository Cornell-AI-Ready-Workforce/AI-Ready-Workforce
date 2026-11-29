"""Model-facing results for change-set tool calls that did not compile."""

from __future__ import annotations

from typing import Any


_CHANGESET_COMPILE_ERROR_MESSAGES = {
    "write_file_no_op": "The write call changed nothing: the content is the same as the current file. If the file already does what the user asked, say so in your reply. Otherwise send the changed content.",
    "stale_base_revision": "The {tool} call did not apply: the revision you sent is not the file's current revision. Use the current revision of the file from Current file reads or a new read, then send the {tool} call again.",
    "base_revision_id_invalid": "The {tool} call did not apply: base_revision_id must be a revision id with text. Send the revision id of the file from Current file reads or your latest read.",
    "output_contract_violation": "The {tool} call did not apply: it breaks the output HTML contract. rule, element_id, rule_detail and hint describe the first problem; violations lists up to 10 more. Fix every problem, then send the {tool} call again.",
}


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
