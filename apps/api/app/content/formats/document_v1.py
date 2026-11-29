"""Retained document_v1 validation and read projections.

The registry refuses new writes. Stored documents keep their projection bytes.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial
from typing import Any

from app.content.formats import plain
from app.content.formats.plain import PROJECTIONS, unchanged
from app.content.formats.spec import NO_SAVE, FormatContentError, FormatProfile, FormatSpec
from app.schemas.documents import CandidateWorkspaceDocumentError, check_document_blocks, check_document_presentation, is_document_v1, validate_document_v1


def validate(content: Any, metadata: Mapping | None) -> None:
    try:
        check_document_presentation((metadata or {}).get("presentation_type"))
        if isinstance(content, Mapping):
            check_document_presentation(content.get("presentation_type"))
            check_document_blocks(content.get("blocks"))
        if is_document_v1(content):
            validate_document_v1(content)
    except CandidateWorkspaceDocumentError as exc:
        raise FormatContentError(str(exc)) from exc


def scoring_text(content: Any) -> str:
    """Saved-revision evidence of a document is its submission Markdown; other bodies stay raw."""
    return plain.submission_markdown(content) if is_document_v1(content) else plain.scoring_text(content)


def profile(content: Any, metadata: Mapping | None) -> FormatProfile | None:
    if not isinstance(content, Mapping):
        return None
    return {"document": "document", "email": "email"}.get(
        content.get("presentation_type"))


SPEC = FormatSpec(format_id="document_v1", save_shapes=NO_SAVE, validate=validate,
                  canonicalize=unchanged, profile=profile, **{**PROJECTIONS, "scoring_text": scoring_text,
                  "feedback_evidence_text": partial(plain.evidence_text, document=True),
                  "document_text": partial(plain.document_text, document=True)})
