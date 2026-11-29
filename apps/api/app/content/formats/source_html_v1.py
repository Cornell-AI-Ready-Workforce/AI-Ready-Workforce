"""`source_html_v1`: read-only source material (architecture/source-html-v1.md).

Every write runs the static checks and stores the body as authored. `read`,
grep, shell snapshots, feedback evidence, scoring evidence and sources, segments
and previews use the plain `render_source_text`; only surfaces that render Markdown
(submission display, employer `content_markdown`) use `render_source_markdown`.
Nobody saves a source.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.content.formats.plain import retained, unchanged
from app.content.formats.profiles import html_profile
from app.content.formats.spec import EmployerView, FormatContentError, FormatProfile, FormatSpec, NO_SAVE
from app.content.source_html_rules import SourceHTMLValidationError
from app.core.source_html import extract_source_text, render_source_markdown, render_source_text, validate_source_html


class SourceContentError(FormatContentError):
    def __init__(self, error: SourceHTMLValidationError) -> None:
        self.error = error
        super().__init__(f"source_html_invalid:{error.rule}")


def validate(content: Any, metadata: Mapping | None) -> None:
    try:
        validate_source_html(content)
    except SourceHTMLValidationError as exc:
        raise SourceContentError(exc) from exc


def text(content: Any) -> str:
    return render_source_text(extract_source_text(content))


def markdown(content: Any) -> str:
    return render_source_markdown(extract_source_text(content))


def profile(content: Any, metadata: Mapping | None) -> FormatProfile | None:
    return html_profile(content, ("document", "email", None))


def employer_view(content: Any) -> EmployerView:
    return EmployerView(markdown(content), {}, None, False)


SPEC = FormatSpec(
    format_id="source_html_v1",
    save_shapes=NO_SAVE,
    validate=validate,
    canonicalize=unchanged,
    profile=profile,
    read_text=text,
    grep_text=text,
    submission_markdown=retained(markdown),
    scoring_text=text,
    material_scoring_text=text,
    feedback_evidence_text=text,
    document_text=text,
    segment_text=text,
    preview_text=text,
    employer_view=employer_view,
)
