"""Change-set content validation and the inline-write-only repair boundary."""

from typing import Any

from app.content.formats.output_html_v1 import canonicalize_assistant_write
from app.content.formats.refusals import assistant_write_code
from app.content.output_html_rules import OutputHTMLValidationError
from app.services.candidate_workspace_change_errors import CandidateWorkspaceChangeCompilerError
from app.services.candidate_workspace_change_compiler_support import _canonical_content


def canonical_inline_write(content: Any, metadata: dict[str, Any]) -> tuple[Any, list[dict]]:
    if metadata.get('content_mode') != 'output_html_v1' or not isinstance(content, str):
        return _canonical_content(content, metadata), []
    try:
        return canonicalize_assistant_write(content)
    except OutputHTMLValidationError as exc:
        # The full collector already ran on the repaired tree. Passing the original
        # body to assistant_write_code would put the repaired faults back in the list.
        raise CandidateWorkspaceChangeCompilerError(assistant_write_code(exc)) from exc
