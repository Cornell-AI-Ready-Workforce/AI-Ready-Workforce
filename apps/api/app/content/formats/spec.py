"""The FormatSpec contract of architecture/workspace-formats.md."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal, NamedTuple

# Every value of the durable revision `format` column and the API `format` field.
FORMAT_IDS = (
    "text", "csv", "json", "workbook", "html_text", "binary",
    "document_v1", "deck_html_v1", "output_html_v1", "source_html_v1",
)
PURGED_UNKNOWN = "purged_unknown"
STORED_FORMATS = (*FORMAT_IDS, PURGED_UNKNOWN)
FormatProfile = Literal["document", "email", "spreadsheet", "deck"]

# Candidate save bodies, as the repository Save path names them.
TEXT_SAVE = frozenset({"content"})
DECK_SAVE = frozenset({"deck_transaction_v1"})
OUTPUT_SAVE = frozenset({"output_transaction_v1"})
NO_SAVE: frozenset[str] = frozenset()


class FormatError(ValueError):
    """The registry refuses a body or a content mode; str(exc) is a sanitized error code."""


class FormatUnknownError(FormatError):
    """A content mode or stored format names no registered format."""

    def __init__(self) -> None:
        super().__init__("format_unknown")


class FormatContentError(FormatError):
    """A body breaks its format's write contract."""


class EmployerView(NamedTuple):
    content_markdown: str
    content_json: dict
    content_html: str | None
    deck_unrenderable: bool


Projection = Callable[[Any], str]


@dataclass(frozen=True)
class FormatSpec:
    """One format: write contract, save shapes and one projection per caller group.

    Projections that produce different bytes today stay separate fields, even
    when several formats share one implementation.
    """

    format_id: str
    save_shapes: frozenset[str]
    validate: Callable[[Any, Mapping | None], None]
    canonicalize: Callable[[Any, Mapping | None], Any]
    profile: Callable[[Any, Mapping | None], FormatProfile | None]
    read_text: Projection
    grep_text: Projection
    submission_markdown: Projection
    scoring_text: Projection
    material_scoring_text: Projection
    feedback_evidence_text: Projection
    document_text: Projection
    segment_text: Projection
    preview_text: Projection
    employer_view: Callable[[Any], EmployerView]

    @property
    def format_editable(self) -> bool:
        return bool(self.save_shapes)
