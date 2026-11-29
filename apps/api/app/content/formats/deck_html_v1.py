"""`deck_html_v1`: frozen HTML decks (H9, architecture/deck-html-v1.md).

Every write validates and canonicalizes the deck. Text projections use the
deck Markdown, except `read_text` and `material_scoring_text` (raw HTML). A
body that is not a string falls back to the shared projection where the
callers did before the registry.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from lxml import etree, html

from app.content.deck_html_rules import DeckHTMLValidationError
from app.content.formats import plain
from app.content.formats.spec import DECK_SAVE, EmployerView, FormatProfile, FormatSpec
from app.core.deck_html import (
    canonicalize_deck, deck_html_to_markdown, extract_deck_text, parse_deck, render_deck_text,
)


def validate(content: Any, metadata: Mapping | None) -> None:
    parse_deck(content)


def canonicalize(content: Any, metadata: Mapping | None) -> str:
    return canonicalize_deck(content).decode("utf-8")


def profile(content: Any, metadata: Mapping | None) -> FormatProfile:
    return "deck"


def grep_text(content: Any) -> str:
    return deck_html_to_markdown(content) if isinstance(content, str) else plain.markdown_or_json(content)


def _recovered_text(content: str) -> str:
    """The text of stored HTML that fails deck validation; that HTML is never rendered."""
    try:
        deck = html.document_fromstring(content if content.strip() else '<html></html>')
        return render_deck_text(deck, extract_deck_text(deck))
    except (etree.ParserError, ValueError, IndexError, AttributeError):
        return ''


def scoring_text(content: Any) -> str:
    """Saved-revision evidence is the submission Markdown; failing stored HTML gives its recovered text."""
    if not isinstance(content, str):
        return plain.scoring_text(content)
    try:
        return deck_html_to_markdown(content)
    except DeckHTMLValidationError:
        return _recovered_text(content)


def employer_view(content: Any) -> EmployerView:
    if not isinstance(content, str):
        return plain.employer_view(content)
    try:
        deck = parse_deck(content)
        return EmployerView(render_deck_text(deck, extract_deck_text(deck)), {}, content, False)
    except DeckHTMLValidationError:
        # Stored HTML is never rendered on this path. Recover its text only.
        return EmployerView(_recovered_text(content), {}, None, True)


SPEC = FormatSpec(
    format_id="deck_html_v1",
    save_shapes=DECK_SAVE,
    validate=validate,
    canonicalize=canonicalize,
    profile=profile,
    read_text=plain.markdown_or_json,
    grep_text=grep_text,
    submission_markdown=plain.retained(deck_html_to_markdown),
    scoring_text=scoring_text,
    material_scoring_text=plain.scoring_text,
    feedback_evidence_text=deck_html_to_markdown,
    document_text=deck_html_to_markdown,
    segment_text=deck_html_to_markdown,
    preview_text=deck_html_to_markdown,
    employer_view=employer_view,
)
