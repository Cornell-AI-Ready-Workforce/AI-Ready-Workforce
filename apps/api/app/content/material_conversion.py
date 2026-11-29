"""Deterministic conversion of authored materials to the HTML formats (H34).

Contract: architecture/instruments-and-evidence.md § Material formats. `converted_mode` says what a
candidate-visible material becomes, and `convert_material` builds it:

- An editable draft (a deliverable or an `ai_draft`) in Markdown or `document_v1` becomes
  `output_html_v1` in its profile template (app/resources/output_templates/): `email` for an
  email, else `document`. A `deck_html_v1` deck becomes the `deck` profile and keeps its slides,
  layouts and data-ids.
- Any other Markdown or `document_v1` material becomes a static `source_html_v1` document: the
  strict head prefix, a document or email profile, no stylesheet or script. A source without a script needs
  no browser load, so the converter stamps it (`static_source_stamp`).
- Data files (H4), reviewer-only materials, the AI-use policy (verbatim, as in Form B), bodies
  already in an HTML format and every other material keep their bytes.

A reviewer key's price catalog quotes a source's text. `reanchored_catalog` moves each quote that
cites a converted source onto that source's text projection, which the catalog check reads.

Source emails store field values without labels; their text projection restores the labels.
A source's title is its first heading, else its subject, else its file name.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
import html
import json
from pathlib import Path
import re
from typing import Any

from lxml import html as lxml_html

from app.content.deck_html_rules import DeckHTMLValidationError
from app.content.formats.registry import is_access_marker
from app.content.material_blocks import (
    Code, ElementIds, Field, Heading, Inline, ListBlock, MaterialConversionError, Paragraph, Quote, Row, Rule, Table,
    authored_ids, document_blocks, markdown_blocks, markdown_email_blocks,
)
from app.content.material_source_html import _inline_html, source_document
from app.content.output_html_rules import OutputHTMLValidationError
from app.content.source_html_rules import STAMP_KEY
from app.core.deck_html import canonicalize_authored_deck, parse_deck
from app.core.output_html import canonicalize_output
from app.core.source_html import static_source_stamp

TEMPLATES = Path(__file__).resolve().parents[1] / "resources" / "output_templates"
MARKDOWN_TYPES = frozenset({"md", "markdown"})
OUTPUT_FIELDS = ("from", "to", "cc", "bcc", "subject")  # the date is system-owned (output-html-v1.md)
_MAIN = re.compile(r"(<main data-(?:doc|deck)>).*(</main>)", re.DOTALL)


def converted_mode(material_id: str, metadata: Mapping[str, Any]) -> str | None:
    """The HTML format this material becomes, or None when it keeps its bytes."""
    if metadata.get("candidate_visible") is not True or material_id == "ai_use_policy":
        return None
    mode = metadata.get("content_mode")
    if is_access_marker(mode):
        # A scoring access marker names no format; the artifact type says whether the body is Markdown.
        # `full` converts: scoring reads the format id that replaces it as full access
        # (projections/scoring_input.py _candidate_content_mode). `convert_material` refuses `summary`.
        mode = None
    if mode == "deck_html_v1":
        return "output_html_v1"
    if mode == "document_v1" or (mode is None and str(metadata.get("artifact_type", "")).lower() in MARKDOWN_TYPES):
        return "output_html_v1" if _editable(metadata) else "source_html_v1"
    return None


def convert_material(material_id: str, title: str, content: str,
                     metadata: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """The body and metadata of a material that `converted_mode` converts; the path stays as authored."""
    target = converted_mode(material_id, metadata)
    if target is None:
        raise ValueError(f"material_conversion_not_applicable:{material_id}")
    mode = metadata.get("content_mode")
    if isinstance(mode, str) and is_access_marker(mode) and mode.strip().lower() == "summary":
        # The format id would replace the marker and turn summary access into full (see converted_mode).
        # No field separates scoring access from the format, so this conversion is refused.
        raise MaterialConversionError(
            f"material_conversion_summary_access:format_id_would_grant_full_access:{material_id}")
    try:
        body = _convert(content, metadata, target, title)
    except MaterialConversionError as exc:
        raise MaterialConversionError(f"{exc}:{material_id}") from exc
    converted = {key: value for key, value in metadata.items() if key not in ("presentation_type", STAMP_KEY)}
    converted.update(artifact_type="html", content_mode=target)
    if target == "source_html_v1":
        converted[STAMP_KEY] = static_source_stamp(body)
    return body, converted


def reanchored_catalog(metadata: Mapping[str, Any], texts: Mapping[str, str]) -> dict[str, Any] | None:
    """The reviewer metadata with each catalog `source_quote` that cites a converted source (`texts`: source
    id to its `render_source_text`) moved onto that text, or None when no quote changes. A quote whose
    words the text does not hold in the same order is refused, because its citation would no longer match."""
    catalog = metadata.get("price_catalog")
    if not isinstance(catalog, dict) or not isinstance(catalog.get("services"), dict):
        return None
    services: dict[str, Any] = {}
    for name, row in catalog["services"].items():
        text = texts.get(str(row.get("source_id"))) if isinstance(row, dict) else None
        quote = row.get("source_quote") if text is not None else None
        if text is None or (isinstance(quote, str) and quote in text):
            services[name] = row
            continue
        words = quote.split() if isinstance(quote, str) else []
        match = re.search(r"\s+".join(map(re.escape, words)), text) if words else None
        if match is None:
            raise MaterialConversionError(f"material_conversion_invalid:catalog_quote:{name}")
        services[name] = {**row, "source_quote": match[0]}
    if services == catalog["services"]:
        return None
    return {**metadata, "price_catalog": {**catalog, "services": services}}


def _editable(metadata: Mapping[str, Any]) -> bool:
    deliverable = metadata.get("deliverable")
    return bool(isinstance(deliverable, str) and deliverable.strip() or metadata.get("ai_draft"))


def _convert(content: str, metadata: Mapping[str, Any], target: str, title: str) -> str:
    mode = metadata.get("content_mode")
    if mode == "deck_html_v1":
        return output_deck(content)
    if mode == "document_v1":
        try:
            presentation, blocks = document_blocks(json.loads(content))
        except json.JSONDecodeError as exc:
            raise MaterialConversionError("material_conversion_invalid:document_json") from exc
    else:
        presentation = "email" if metadata.get("presentation_type") == "email" else "document"
        blocks = markdown_email_blocks(content) if presentation == "email" else markdown_blocks(content)
    if target == "source_html_v1":
        return source_document(blocks, title=_source_title(blocks) or Path(title).name, email=presentation == "email")
    return output_document(blocks, "email" if presentation == "email" else "document")


def _plain(inlines: tuple[Inline, ...]) -> str:
    return "".join(node[1] if node[0] in ("text", "code") else " " if node[0] == "br" else _plain(node[-1])
                   for node in inlines).strip()


def _source_title(blocks: list[Any]) -> str:
    for block in blocks:
        if isinstance(block, Heading) and _plain(block.inlines):
            return _plain(block.inlines)
    return next((_plain(block.inlines) for block in blocks if isinstance(block, Field) and block.name == "subject"), "")


# Outputs


def output_document(blocks: list[Any], profile: str) -> str:
    """The profile template with these blocks as its body; an empty body keeps the template's."""
    template = (TEMPLATES / f"{profile}.html").read_text(encoding="utf-8")
    ids = ElementIds(authored_ids(blocks))
    body = [block for block in blocks if not (profile == "email" and isinstance(block, Field))]
    if profile == "email":
        values: dict[str, Field] = {}
        for block in blocks:
            if isinstance(block, Field) and block.name in OUTPUT_FIELDS:
                if block.name in values:
                    raise MaterialConversionError(f"material_conversion_invalid:email_field_repeated:{block.name}")
                values[block.name] = block
        # A field's id is its name, as in the template, unless an authored body element keeps that id.
        header = "".join(f'<p data-field="{name}" data-id="{ids.named(name, "")}">'
                         f'{_inline_html(values[name].inlines) if name in values else ""}</p>'
                         for name in OUTPUT_FIELDS)
        text = _output_blocks(body, ids) or f'<p data-id="{ids.numbered("", "p")}"></p>'
        main = f"<header data-email>{header}</header>\n<section data-body>\n{text}\n</section>"
    elif body:
        main = _output_blocks(body, ids)
    else:
        return _canonical(template)
    return _canonical(_MAIN.sub(lambda match: f"{match[1]}\n{main}\n{match[2]}", template, count=1))


def _canonical(document: str) -> str:
    try:
        return canonicalize_output(document).decode("utf-8")
    except OutputHTMLValidationError as exc:
        raise MaterialConversionError(f"material_conversion_invalid:{exc.rule}") from exc


def _output_blocks(blocks: list[Any], ids: ElementIds) -> str:
    parts: list[str] = []
    for index, block in enumerate(blocks):
        parts.append(_output_block(block, ids))
        following = blocks[index + 1] if index + 1 < len(blocks) else None
        if isinstance(block, Heading) and (following is None or isinstance(following, Heading)):
            # A heading needs a paragraph after it: candidates type into existing elements.
            parts.append(f'<p data-id="{ids.numbered("", "p")}"></p>')
    return "\n".join(parts)


def _text_element(tag: str, inlines: tuple[Inline, ...], element_id: str) -> str:
    return f'<{tag} data-id="{element_id}">{_inline_html(inlines)}</{tag}>'


def _output_block(block: Any, ids: ElementIds) -> str:
    if isinstance(block, Heading):
        return _text_element(f"h{min(block.level, 4)}", block.inlines, ids.keep(block.id, "", "h"))
    if isinstance(block, Paragraph):
        return _text_element("p", block.inlines, ids.keep(block.id, "", "p"))
    if isinstance(block, Field):
        return _text_element("p", ((("text", f"{block.name.capitalize()}: "),) + block.inlines), ids.keep(block.id, "", "p"))
    if isinstance(block, ListBlock):
        items: list[str] = []
        _output_items(block, ids, items)
        tag = "ol" if block.ordered else "ul"
        return f"<{tag}>{''.join(items)}</{tag}>"
    if isinstance(block, Quote):
        return _text_element("blockquote", _joined(block.blocks, "quote"), ids.numbered("", "q"))
    if isinstance(block, Code):
        lines = block.text.split("\n")
        inlines = tuple(node for index, line in enumerate(lines) for node in ((("br",),) if index else ()) + (("text", line),))
        return _text_element("p", inlines, ids.numbered("", "p"))
    if isinstance(block, Table):
        table = ids.numbered("", "t")
        rows = []
        if block.head:
            rows.append(f"<thead>{_output_row(block.head, ids.named(table, '-head'), ids, (table, '-h'))}</thead>")
        if block.rows:
            rows.append("<tbody>" + "".join(_output_row(row, ids.keep(row.id, table, "-r"), ids, None)
                                            for row in block.rows) + "</tbody>")
        return f"<table>{''.join(rows)}</table>"
    if isinstance(block, Rule):
        return "<hr>"
    raise MaterialConversionError(f"material_conversion_unsupported:{type(block).__name__.lower()}")


def _joined(blocks: tuple[Any, ...], construct: str) -> tuple[Inline, ...]:
    """Paragraphs as one text element, separated by line breaks; output text elements hold no blocks."""
    if any(not isinstance(block, Paragraph) for block in blocks):
        raise MaterialConversionError(f"material_conversion_unsupported:{construct}_block")
    return tuple(node for index, block in enumerate(blocks) for node in ((("br",),) if index else ()) + block.inlines)


def _output_items(block: ListBlock, ids: ElementIds, items: list[str]) -> None:
    """Nested items follow their parent in one list because an output `li` holds only text."""
    for item in block.items:
        paragraphs = tuple(part for part in item if isinstance(part, Paragraph))
        first_id = paragraphs[0].id if paragraphs else None
        items.append(_text_element("li", _joined(paragraphs, "list_item"), ids.keep(first_id, "", "li")))
        for part in item:
            if isinstance(part, ListBlock):
                _output_items(part, ids, items)
            elif not isinstance(part, Paragraph):
                raise MaterialConversionError("material_conversion_unsupported:list_item_block")


def _output_row(row: Row, row_id: str, ids: ElementIds, cells_at: tuple[str, str] | None) -> str:
    """Generated ids follow the templates: `t1-head` with `t1-h1`, body rows `t1-r1` with `t1-r1c1`."""
    base, marker = cells_at or (row_id, "c")
    cells = "".join(_text_element("th" if cell.header else "td", cell.inlines, ids.keep(cell.id, base, marker))
                    for cell in row.cells)
    return f'<tr data-id="{row_id}">{cells}</tr>'


# Decks


def output_deck(content: str) -> str:
    """A deck_html_v1 deck in the output deck template: slides, layouts, text and data-ids stay.

    The template stylesheet replaces the deck's, so `style` attributes (which name deck tokens) go.
    Rows get the ids the output contract requires, a two-column slide gets the template's grid
    wrapper, and a slide without notes gets an empty notes element (H19)."""
    try:
        root = parse_deck(canonicalize_authored_deck(content))
    except DeckHTMLValidationError as exc:
        raise MaterialConversionError(f"material_conversion_invalid:{exc.rule}") from exc
    # Every deck id stays where it is, so generated ids avoid them all.
    ids = ElementIds((), reserved=(str(element.get("data-id")) for element in root.iter() if element.get("data-id")))
    slides = []
    for original in root.find(".//main").iterchildren(tag="section"):
        slide = deepcopy(original)
        slide.tail = None
        for element in slide.iter():
            element.attrib.pop("style", None)
        slide_id = str(slide.get("data-id"))
        for table in slide.iter("table"):
            for row in table.findall("thead/tr"):
                row.set("data-id", ids.named(slide_id, "-head"))
            for number, row in enumerate(table.xpath("tbody/tr|tr"), 1):
                row.set("data-id", ids.named(slide_id, f"-r{number}"))
        columns = [child for child in slide if child.tag == "div"]
        if slide.get("data-layout") == "two-column" and len(columns) > 1:
            wrapper = lxml_html.Element("div")
            columns[0].addprevious(wrapper)
            for column in columns:
                wrapper.append(column)
        if not any(child.tag == "aside" for child in slide):
            notes = lxml_html.Element("aside", {"data-notes": "", "data-id": ids.named(slide_id, "-notes")})
            slide.append(notes)
        slides.append(lxml_html.tostring(slide, encoding="unicode"))
    template = (TEMPLATES / "deck.html").read_text(encoding="utf-8")
    title = html.escape(root.findtext(".//title") or "", quote=False)
    document = template.replace("<title></title>", f"<title>{title}</title>", 1)
    return _canonical(_MAIN.sub(lambda match: match[1] + "\n" + "\n".join(slides) + "\n" + match[2], document, count=1))
