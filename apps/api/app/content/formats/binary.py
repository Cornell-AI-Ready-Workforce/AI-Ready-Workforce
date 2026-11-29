"""`binary`: the base64 envelope of a shell output, download-only, whatever its extension.

Submission, grep and the employer report show one size line instead of the
envelope. Feedback evidence and session segments keep the envelope values.
Read and scoring keep the envelope JSON. Change these bytes only with approval.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping
from typing import Any

from app.content.formats import plain
from app.content.formats.plain import PROJECTIONS, unchanged
from app.content.formats.spec import EmployerView, FormatContentError, FormatSpec, NO_SAVE


def is_base64_envelope(content: Any) -> bool:
    return (
        isinstance(content, dict)
        and set(content) == {"encoding", "data"}
        and content.get("encoding") == "base64"
        and isinstance(content.get("data"), str)
    )


def validate(content: Any, metadata: Mapping | None) -> None:
    if not is_base64_envelope(content):
        raise FormatContentError("binary_envelope_invalid")
    try:
        base64.b64decode(content["data"], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise FormatContentError("binary_envelope_invalid") from exc


def size_line(content: dict[str, str]) -> str:
    return f"[binary file: {len(base64.b64decode(content['data']))} bytes]"


def grep_text(content: Any) -> str:
    """A purged revision keeps the shared projection."""
    return size_line(content) if is_base64_envelope(content) else plain.markdown_or_json(content)


def employer_view(content: Any) -> EmployerView:
    return EmployerView(size_line(content), {}, None, False)


SPEC = FormatSpec(format_id="binary", save_shapes=NO_SAVE, validate=validate, canonicalize=unchanged,
                  profile=plain.no_profile, **{
    **PROJECTIONS,
    "grep_text": grep_text,
    "submission_markdown": plain.retained(size_line),
    "feedback_evidence_text": plain.values_text,
    "document_text": plain.frozen_document_text,
    "employer_view": employer_view,
})
