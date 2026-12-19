"""Material metadata and content checks shared by curation_sync and scenario bundles.

Kept free of database imports: curation_sync runs over HTTP without AIW_DATABASE_URL.
"""

from __future__ import annotations

from typing import Any

from app.content.deck_html_rules import DeckHTMLValidationError
from app.content.output_html_rules import OutputHTMLValidationError
from app.core.deck_html import canonicalize_authored_deck
from app.core.output_html import canonicalize_output
from app.schemas.documents import check_document_presentation
from app.content.material_retirement import refuse_retired_material


def validate_material_metadata(metadata: object, label: object) -> dict[str, Any]:
    """Check one material's metadata mapping; ``label`` names it in errors."""
    if not isinstance(metadata, dict):
        raise ValueError(
            f"material metadata must be a mapping: {label}"
        )
    missing = [
        key
        for key in ("id", "path", "artifact_type", "deliverable")
        if key not in metadata
    ]
    if missing:
        raise ValueError(
            f"material metadata requires artifact_type and deliverable "
            f"plus id and path: {label}; missing={','.join(missing)}"
        )
    deliverable = metadata.get("deliverable")
    deliverable_label = metadata.get("deliverable_label")
    is_candidate_deliverable = (
        metadata.get("candidate_visible") is True
        and isinstance(deliverable, str)
        and deliverable.strip()
    )
    if is_candidate_deliverable and (
        not isinstance(deliverable_label, str)
        or not deliverable_label.strip()
    ):
        raise ValueError(
            "material metadata deliverable_label must be non-empty for "
            f"candidate-visible deliverable: {label}"
        )
    if is_candidate_deliverable and not metadata.get("ai_draft"):
        raise ValueError(
            "material metadata requires truthy ai_draft for candidate-visible "
            f"deliverable: {label}; missing=ai_draft"
        )
    presentation_type = metadata.get("presentation_type")
    check_document_presentation(presentation_type)
    if presentation_type is not None and presentation_type not in {
        "document",
        "email",
    }:
        raise ValueError(
            f"material metadata presentation_type must be document or email: {label}"
        )
    return metadata


def authored_material_content(content: str, metadata: dict[str, Any], label: object, *, stored: bool = False) -> str:
    """Canonicalize outputs and preserve deck ID stamping when rebuilding stored revisions."""
    refuse_retired_material(content, metadata, label, stored=stored)
    if metadata.get("content_mode") == "output_html_v1":
        try:
            return canonicalize_output(content).decode("utf-8")
        except OutputHTMLValidationError as exc:
            raise ValueError(f"output_html_invalid:{exc.rule}: {label}") from exc
    if metadata.get("content_mode") != "deck_html_v1":
        return content
    if metadata["artifact_type"] != "html":
        raise ValueError(f"deck_artifact_type: material must use html: {label}")
    try:
        return canonicalize_authored_deck(content).decode("utf-8")
    except DeckHTMLValidationError as exc:
        raise ValueError(f"deck_html_invalid:{exc.rule}: {label}") from exc
