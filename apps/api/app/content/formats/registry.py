"""`resolve_format`: the only workspace format detection (architecture/workspace-formats.md)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.content.formats import (
    binary, csv, deck_html_v1, document_v1, html_text, json, output_html_v1, purged_unknown, source_html_v1, text,
    workbook,
)
from app.content.formats.spec import FormatContentError, FormatSpec, FormatUnknownError, PURGED_UNKNOWN
from app.schemas.documents import is_document_v1

# Registration point: one module per format ID in spec.STORED_FORMATS.
_REGISTRY: dict[str, FormatSpec] = {
    module.SPEC.format_id: module.SPEC
    for module in (text, csv, json, workbook, html_text, binary, document_v1, deck_html_v1, output_html_v1,
                   source_html_v1, purged_unknown)
}
_FORMAT_MARKERS = frozenset({"document_v1", "deck_html_v1", "output_html_v1", "source_html_v1"})
# Scoring access markers belong to projections/scoring_input.py; it accepts them in any case and padding.
_ACCESS_MARKERS = frozenset({"full", "summary"})
_DATA_FORMATS = {"csv": "csv", "json": "json", "xlsx": "workbook", "xls": "workbook", "html": "html_text", "htm": "html_text"}
# ASCII whitespace only, so the backfill SQL in alembic/versions/20261102_0001_revision_format.py matches.
_SPACE = " \t\n\r\f\v"


def is_access_marker(mode: Any) -> bool:
    """A scoring access marker (`full`, `summary`) in any case and ASCII padding; it names no format."""
    return isinstance(mode, str) and mode.strip(_SPACE).lower() in _ACCESS_MARKERS


def format_spec(format_id: str) -> FormatSpec:
    spec = _REGISTRY.get(format_id)
    if spec is None:
        raise FormatUnknownError()
    return spec


def _extension_format(artifact: Mapping[str, Any] | None, metadata: Mapping[str, Any]) -> str:
    artifact_type = str((artifact or {}).get("artifact_type") or "").strip(_SPACE).lower()
    if artifact_type in _DATA_FORMATS:
        return _DATA_FORMATS[artifact_type]
    path = str(metadata.get("path") or (artifact or {}).get("title") or "").strip(_SPACE).replace("\\", "/")
    name = path.rsplit("/", 1)[-1].strip(_SPACE)
    extension = name.rsplit(".", 1)[-1].strip(_SPACE).lower() if "." in name else ""
    return _DATA_FORMATS.get(extension, "text")


def resolve_format(artifact: Mapping[str, Any] | None, revision: Mapping[str, Any]) -> FormatSpec:
    """Resolve one revision's format; `artifact` supplies artifact_type and title when known.

    A revision without content (purged) keeps its stored `format`.
    """
    content = revision.get("content")
    if content is None and revision.get("format") is not None:
        return format_spec(revision["format"])
    metadata = revision.get("metadata")
    metadata = metadata if isinstance(metadata, Mapping) else {}
    mode = metadata.get("content_mode")
    if isinstance(mode, str) and mode in _FORMAT_MARKERS:
        return format_spec(mode)
    if content is None:
        return format_spec(PURGED_UNKNOWN)
    if mode is not None and not is_access_marker(mode):
        raise FormatUnknownError()
    if binary.is_base64_envelope(content):
        return binary.SPEC
    if is_document_v1(content):
        return document_v1.SPEC
    return format_spec(_extension_format(artifact, metadata))


def canonical_write(content: Any, metadata: Mapping[str, Any] | None,
                    artifact: Mapping[str, Any] | None = None) -> tuple[Any, str]:
    """Validate and canonicalize one body for storage; return it with its durable format ID."""
    spec = resolve_format(artifact, {"content": content, "metadata": metadata})
    if spec.format_id == "document_v1":
        raise FormatContentError("format_retired")
    spec.validate(content, metadata)
    content = spec.canonicalize(content, metadata)
    return content, spec.format_id
