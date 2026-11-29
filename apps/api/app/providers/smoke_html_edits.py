"""Deterministic smoke edits of HTML files: one text element of a deck or an output file gains
the marker sentence, and the edited tree must pass its contract (deck-html-v1.md, output-html-v1.md)."""

from __future__ import annotations

import html
import re
from typing import Any

from lxml import etree

from app.content.deck_html_rules import TEXT_TAGS as DECK_TEXT_TAGS
from app.content.output_html_rules import TEXT_TAGS as OUTPUT_TEXT_TAGS
from app.content.deck_html_rules import DeckHTMLValidationError
from app.content.output_html_rules import OutputHTMLValidationError
from app.core.deck_html import flatten_text, parse_deck
from app.core.output_html import parse_output

MARKER = " Smoke-provider draft update."
HTML_MODES = ("deck_html_v1", "output_html_v1")
# A context chip names its file label, then its element (a deck chip with its slide, an output
# chip with a slide only inside a deck profile), then quotes the selection in the fence.
_CHIP = re.compile(r"\[Workspace source: ([^\n]*?)\]\n\[(?:Deck element|Element): ([a-z0-9][a-z0-9-]{0,63})"
                   r"(?: · slide \d+)?\][^\n]*\n[^\n]*\n<<selected_text>>\n((?s:.*?))\n<</selected_text>>")
# A canonical p or li: a text element holds only inline marks, so its first end tag closes it.
_TEXT_ELEMENT = re.compile(r"<(p|li)\b([^>]*)>((?s:.*?))</\1>")
_TITLE = re.compile(r"<title>((?s:.*?))</title>")
# mode: (parse, text tags, the tags an edit without a chip falls back to)
_RULES = {
    "deck_html_v1": (parse_deck, DECK_TEXT_TAGS, {"h1", "h2", "h3", "p", "li"}),
    "output_html_v1": (parse_output, OUTPUT_TEXT_TAGS, {"p", "li"}),
}


def _parsed(content: str, mode: str):
    """The validated tree, or None for a stored body that fails its contract: the smoke provider
    then makes no edit and replies, never raises."""
    try:
        return _RULES[mode][0](content)
    except (DeckHTMLValidationError, OutputHTMLValidationError):
        return None


def html_mode(item: dict[str, Any]) -> str | None:
    """The HTML content mode of a manifest entry, a read result or an artifact with its latest revision."""
    revision = item.get("latest_revision")
    metadata = item.get("metadata") or (revision.get("metadata") if isinstance(revision, dict) else None) or {}
    mode = item.get("content_mode") or metadata.get("content_mode")
    return mode if mode in HTML_MODES else None


def element_chip(request: str) -> tuple[str, str, str] | None:
    """The file label, element id and selected text of the first element chip."""
    chip = _CHIP.search(request)
    return (chip[1], chip[2], chip[3]) if chip else None


def prompt_element_chip(prompt: str) -> tuple[str, str, str] | None:
    """`element_chip` of the request section of a smoke prompt."""
    label = "User message:\n" if "User message:\n" in prompt else "Candidate message:\n"
    return element_chip(prompt.rsplit(label, 1)[-1])


def window_title(window: str, label: str, title: str) -> bool:
    """`chip_matches` for a file read only from its start: the head comes first, so the label check
    needs no more; the element is found by its text when the patch applies."""
    head = _TITLE.search(window)
    head_title = html.unescape(head[1]) if head else ""
    return label == head_title or (not head_title.strip() and label.startswith(f"{title} · revision "))


def chip_matches(content: str, mode: str, element_id: str, label: str, title: str) -> bool:
    """The file holds the element, and the chip's label names it: its head title, or, for an
    output with an empty head title, its file title and a revision."""
    root, text_tags = _parsed(content, mode), _RULES[mode][1]
    if root is None or not any(node.tag in text_tags and node.get("data-id") == element_id for node in root.iter()):
        return False
    head_title = flatten_text(root.find("head/title"))
    return label == head_title or (not head_title.strip() and label.startswith(f"{title} · revision "))


def window_hunk(window: str, quote: str | None) -> dict[str, str] | None:
    """The edit for a file read only in part: the chip's selected text, as the HTML holds it, gains
    the marker; without a chip the first p or li that is not an email field does, once the window
    holds it whole. The patch then finds the text in the whole file."""
    if quote:
        text = html.escape(quote, quote=False)
        return {"old_text": text, "new_text": text + MARKER}
    element = next((match for match in _TEXT_ELEMENT.finditer(window) if "data-field" not in match[2]), None)
    if element is None:
        return None
    end = f"</{element[1]}>"
    return {"old_text": element[0], "new_text": element[0][:-len(end)] + MARKER + end}


def element_hunk(content: str, mode: str, element_id: str | None) -> dict[str, str] | None:
    """Replace one text element: the chip's element, else the first fallback element.

    An email header field is never the fallback, so an unscoped email edit changes its body. The
    edit is not validated here: the compiler checks it, so a change the contract refuses (text in a
    chart value cell, for example) takes the normal refusal path."""
    _, text_tags, fallback = _RULES[mode]
    root = _parsed(content, mode)
    if root is None:
        return None
    element = next((node for node in root.iter() if node.tag in text_tags and node.get("data-id") == element_id), None)
    if element is None:
        element = next((node for node in root.iter() if node.tag in fallback and node.get("data-field") is None), None)
    if element is None:
        return None
    if element.text is None and not len(element):
        element.text = ""  # as the canonical serializer does, so an empty element keeps its end tag
    before = etree.tostring(element, encoding="unicode", method="html", with_tail=False)
    if len(element):
        element[-1].tail = (element[-1].tail or "") + MARKER
    else:
        element.text = (element.text or "") + MARKER
    return {"old_text": before, "new_text": etree.tostring(element, encoding="unicode", method="html", with_tail=False)}
