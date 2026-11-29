"""Scoring text of stored output_html_v1 and source_html_v1 bodies, parsed as apps/api parses them.

The package does not import apps/api, so this module repeats three apps/api walks on purpose,
over the same parsers with the same options:

- `output_markdown(body)` is render_output_markdown(extract_output_text(...)) of
  app/core/output_html_text.py: lxml with app/core/deck_html.py `_parser()`.
- `element_text(body, data_id)` is the flatten_text of the element that a deck_html_v1 or
  output_html_v1 context item range indexes (candidate_workspace_context.resolve_context_item).
- `source_text(body)` is render_source_text(extract_source_text(...)) of app/core/source_html.py:
  justhtml with the source frame options.

The input is a canonical body that the platform stored after its format checks; this module
runs no check. apps/api/tests/test_aiw_scoring_html_text.py holds each walk equal to apps/api.
"""

import json
import math
import re
from collections.abc import Iterator
from typing import Any

from justhtml import Element, JustHTML, Node
from lxml import html

# Match `required_email_fields` in apps/api/app/resources/output_html_rules.json
# and the labels in apps/api/app/core/output_html_text.py.
REQUIRED_EMAIL_FIELDS = frozenset({"from", "to", "subject"})
FIELD_LABELS = {"from": "From", "to": "To", "cc": "Cc", "bcc": "Bcc", "subject": "Subject"}
HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4}
# app/content/source_html_rules.py.
DATA_BLOCK_ATTRIBUTE = "data-source-data"
DATA_BLOCK_TYPE = "application/json"
# Copied from app.content.source_html_rules so the standalone scorer needs no API import.
SOURCE_EMAIL_FIELDS = ("from", "to", "cc", "bcc", "date", "subject")
TEXT_EXCLUDED_TAGS = frozenset({"script", "style", "template", "noscript"})
BLOCK_TAGS = frozenset(
    {"address", "article", "aside", "blockquote", "body", "caption", "center", "dd", "details"}
    | {"dialog", "dir", "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer", "h1"}
    | {"h2", "h3", "h4", "h5", "h6", "header", "hgroup", "hr", "legend", "li", "listing", "main"}
    | {"menu", "nav", "ol", "optgroup", "option", "p", "plaintext", "pre", "search", "section"}
    | {"summary", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul", "xmp"}
)
SVG_BLOCK_TAGS = frozenset({"text", "title", "desc"})
_WHITESPACE = re.compile(r"\s+")


def _tree(content: str) -> Any:
    """The lxml document of a body: app/core/deck_html.py _parser() over its UTF-8 bytes."""
    parser = html.HTMLParser(encoding="utf-8", no_network=True, recover=False)
    return html.document_fromstring(content.encode("utf-8"), parser=parser)


def _children(node: Any) -> list[Any]:
    return [child for child in node if isinstance(child.tag, str)]


def flatten_text(node: Any) -> str:
    """Descendant text with each br as a line feed (app/core/deck_html.py flatten_text)."""
    parts = [node.text or ""]
    for child in node:
        if isinstance(child.tag, str):
            parts.append("\n" if child.tag == "br" else flatten_text(child))
        parts.append(child.tail or "")
    return "".join(parts)


def element_text(content: str, data_id: str) -> str | None:
    """flatten_text of the first element with this data-id in document order, or None."""
    node = next((node for node in _tree(content).iter() if node.get("data-id") == data_id), None)
    return None if node is None else flatten_text(node)


def _text(node: Any) -> dict[str, Any]:
    return {"id": node.get("data-id"), "text": flatten_text(node)}


def _row_groups(table: Any) -> list[list[Any]]:
    groups: list[list[Any]] = []
    run: list[Any] = []
    for child in _children(table):
        if child.tag == "tr":
            run.append(child)
            continue
        if run:
            groups.append(run)
            run = []
        groups.append(_children(child))
    if run:
        groups.append(run)
    return groups


def _table(table: Any) -> dict[str, Any]:
    rows = []
    for number, group in enumerate(_row_groups(table)):
        occupied: set[tuple[int, int]] = set()
        for index, row in enumerate(group):
            cells, column = [], 0
            for cell in _children(row):
                while (index, column) in occupied:
                    column += 1
                colspan = int(cell.get("colspan", "1"))
                rowspan = min(int(cell.get("rowspan", "1")), len(group) - index)
                occupied.update(
                    (index + down, column + across)
                    for down in range(1, rowspan)
                    for across in range(colspan)
                )
                cells.append(
                    {**_text(cell), "column": column, "colspan": colspan, "rowspan": rowspan}
                )
                column += colspan
            rows.append({"cells": cells, "group": number})
    return {"kind": "table", "rows": rows}


def _nodes(container: Any) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    for child in _children(container):
        tag = child.tag
        if tag in HEADINGS:
            nodes.append({"kind": "heading", **_text(child), "level": HEADINGS[tag]})
        elif tag in ("p", "blockquote"):
            nodes.append({"kind": "paragraph" if tag == "p" else "quote", **_text(child)})
        elif tag in ("ul", "ol"):
            items = [_text(item) for item in _children(child)]
            nodes.append({"kind": "list", "ordered": tag == "ol", "items": items})
        elif tag == "table":
            nodes.append(_table(child))
        elif tag == "figure":
            caption = next(node for node in _children(child) if node.tag == "figcaption")
            if "data-chart" in child.attrib:
                table = _table(next(child.iter("table")))
                nodes.append({"kind": "chart", "caption": _text(caption), "table": table})
            else:
                nodes.append({"kind": "figure", "caption": _text(caption)})
        elif tag in ("div", "section", "header", "footer"):
            nodes.extend(_nodes(child))
    return nodes


def _line(text: str) -> str:
    return text.replace("\n", " ")


def _render_table(table: dict[str, Any]) -> str | None:
    rows = table["rows"]
    if not rows:
        return None
    covered: dict[int, set[int]] = {}
    grid: list[list[str]] = []
    for index, row in enumerate(rows):
        starts = {
            cell["column"]: cell["text"]
            .replace("\\", "\\\\")
            .replace("|", "\\|")
            .replace("\n", " ")
            for cell in row["cells"]
        }
        ends = [cell["column"] + cell["colspan"] for cell in row["cells"]]
        ends += [column + 1 for column in covered.get(index, ())]
        grid.append([starts.get(column, "") for column in range(max(ends, default=0))])
        for cell in row["cells"]:
            for down in range(1, cell["rowspan"]):
                covered.setdefault(index + down, set()).update(
                    range(cell["column"], cell["column"] + cell["colspan"])
                )
    width = max(len(line) for line in grid)
    grid[0] += [""] * (width - len(grid[0]))
    lines = ["| " + " | ".join(line) + " |" for line in grid]
    lines.insert(1, "| " + " | ".join("---" for _ in range(width)) + " |")
    return "\n".join(lines)


def _blocks(nodes: list[dict[str, Any]], heading_offset: int = 0) -> list[str]:
    blocks: list[str | None] = []
    for node in nodes:
        kind = node["kind"]
        if kind == "heading":
            level = min(node["level"] + heading_offset, 6)
            text = node["text"]
            blocks.append("#" * level + " " + _line(text) if text.strip() else None)
        elif kind == "paragraph":
            blocks.append(node["text"])
        elif kind == "quote":
            lines = node["text"].split("\n")
            blocks.append("\n".join(">" + (" " + line if line else "") for line in lines))
        elif kind == "list":
            items = []
            for number, item in enumerate(node["items"], 1):
                prefix = f"{number}. " if node["ordered"] else "- "
                items.append(prefix + item["text"].replace("\n", "\n" + " " * len(prefix)))
            blocks.append("\n".join(items))
        elif kind == "table":
            blocks.append(_render_table(node))
        elif kind in ("chart", "figure"):
            blocks.append(node["caption"]["text"])
            if kind == "chart":
                blocks.append(_render_table(node["table"]))
        elif kind == "slide":
            blocks.append(f"## Slide {node['number']}")
            blocks.extend(_blocks(node["body"], 2))
            if node["notes"] is not None and node["notes"]["text"].strip():
                blocks.append(f"Notes: {node['notes']['text']}")
    return [block for block in blocks if block is not None and block.strip()]


def output_markdown(content: str) -> str:
    """The Markdown of an output_html_v1 body: email fields, then the body in page order."""
    root = _tree(content)
    main = root.find("body/main")
    if main is None:
        raise ValueError("output_html_v1 body has no body/main")
    profile = root.get("data-profile")
    fields: list[tuple[str, str]] = []
    if profile == "email":
        header, body = _children(main)
        fields = [
            (str(field.get("data-field")), flatten_text(field)) for field in _children(header)
        ]
        nodes = _nodes(body)
    elif profile == "deck":
        nodes = []
        for slide in _children(main):
            notes = next((node for node in _children(slide) if node.tag == "aside"), None)
            nodes.append(
                {
                    "kind": "slide",
                    "number": int(str(slide.get("data-slide"))),
                    "body": _nodes(slide),
                    "notes": _text(notes) if notes is not None else None,
                }
            )
    else:
        nodes = _nodes(main)
    # An empty Cc or Bcc field adds no line (output-html-v1.md § Profiles).
    shown = [(name, text) for name, text in fields if name in REQUIRED_EMAIL_FIELDS or text.strip()]
    blocks = ["\n".join(f"{FIELD_LABELS[name]}: {_line(text)}" for name, text in shown)]
    return "\n\n".join([*blocks[: bool(shown)], *_blocks(nodes)])


def _collapse(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


def _is(node: Node, name: str) -> bool:
    return isinstance(node, Element) and node.namespace == "html" and node.name == name


def _descendants(node: Node) -> Iterator[Node]:
    stack = list(reversed(node.children or []))
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.children or []))


def _source_text_of(node: Node) -> str:
    """Descendant text, without template contents (app/core/source_html.py _text)."""
    return "".join(str(child.data) for child in _descendants(node) if child.name == "#text")


def _data_blocks(document: Node) -> Iterator[Element]:
    """Data blocks of any namespace in document order, without template contents."""
    for node in _descendants(document):
        if not isinstance(node, Element) or node.name != "script":
            continue
        attributes = node.attrs or {}
        if (
            attributes.get(DATA_BLOCK_ATTRIBUTE) is not None
            and (attributes.get("type") or "").lower() == DATA_BLOCK_TYPE
        ):
            yield node


def _load_data(text: str, name: str) -> Any:
    """Strict JSON, as app/core/source_html.py _load_data: no repeated keys, NaN or Infinity,
    and no lone surrogate escapes."""

    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        if len({key for key, _ in items}) != len(items):
            raise ValueError("repeated key")
        return dict(items)

    def finite(token: str) -> float:
        number = float(token)
        if not math.isfinite(number):
            raise ValueError("number out of range")
        return number

    def constant(token: str) -> None:
        raise ValueError(token)

    try:
        value = json.loads(
            text, object_pairs_hook=pairs, parse_float=finite, parse_constant=constant
        )
        json.dumps(value, ensure_ascii=False).encode("utf-8")
        return value
    except (ValueError, RecursionError):
        raise ValueError(f"source data block {name!r} is not strict JSON") from None


def source_text(content: str) -> str:
    """The plain text of a source_html_v1 body: title, text blocks, then each data block."""
    document = JustHTML(content, sanitize=False, scripting_enabled=True, iframe_srcdoc=True).root
    root = next(child for child in document.children or [] if _is(child, "html"))
    head = next(child for child in root.children or [] if _is(child, "head"))
    body = next((child for child in root.children or [] if _is(child, "body")), None)
    if body is None:
        raise ValueError("source_html_v1 body is a frameset")
    title = next((child for child in head.children or [] if _is(child, "title")), None)
    email_fields: dict[int, str] = {}
    if root.attrs.get("data-profile") == "email":
        labels = {name: f"{name.capitalize()}: " for name in SOURCE_EMAIL_FIELDS}
        email_fields = {
            id(field): labels[field.attrs["data-field"]]
            for header in _descendants(body)
            if (isinstance(header, Element) and _is(header, "header")
                and "data-email" in header.attrs)
            for field in header.children
            if _is(field, "p") and field.attrs.get("data-field") in labels
        }
    blocks: list[str] = []
    pending: list[str] = []

    def flush() -> None:
        text = _collapse("".join(pending))
        pending.clear()
        if text:
            blocks.append(text)

    stack: list[tuple[Node, bool]] = [(body, False)]
    while stack:
        node, leaving = stack.pop()
        if leaving:
            flush()
        elif node.name == "#text":
            pending.append(str(node.data))
        elif isinstance(node, Element) and node.name not in TEXT_EXCLUDED_TAGS:
            if _is(node, "br"):
                pending.append(" ")
            if (node.namespace == "html" and node.name in BLOCK_TAGS) or (
                node.namespace == "svg" and node.name in SVG_BLOCK_TAGS
            ):
                flush()
                stack.append((node, True))
            if id(node) in email_fields:
                pending.append(email_fields[id(node)])
            stack.extend((child, False) for child in reversed(node.children))
    heading = _collapse(_source_text_of(title)) if title is not None else ""
    parts = [f"# {heading}"] if heading else []
    if blocks:
        parts.append("\n\n".join(blocks))
    for block in _data_blocks(document):
        name = block.attrs[DATA_BLOCK_ATTRIBUTE] or ""
        value = _load_data(_source_text_of(block), name)
        dumped = json.dumps(value, ensure_ascii=False, indent=0)
        runs = (len(run) for run in re.findall("`+", dumped))
        fence = "`" * max(3, 1 + max(runs, default=0))
        parts.append(f"{f'## {_collapse(name)}'.rstrip()}\n\n{fence}json\n{dumped}\n{fence}")
    return "\n\n".join(parts)
