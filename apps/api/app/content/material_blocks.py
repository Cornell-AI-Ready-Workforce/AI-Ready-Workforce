"""The block structure that the material converter (material_conversion.py) renders.

Markdown (CommonMark with GFM tables; raw HTML stays text) and document_v1 bodies parse into the
same blocks, so a source and an output render one structure. Inline nodes are tuples:
("text", str), ("br",), ("code", str), ("strong", nodes), ("em", nodes), ("link", href, nodes).
"""

from __future__ import annotations

from collections.abc import Iterable
import re
from typing import Any, NamedTuple

from markdown_it import MarkdownIt
from markdown_it.token import Token

from app.content.document_operations import _utf16_index
from app.schemas.documents import CandidateWorkspaceDocumentError, validate_document_v1

Inline = tuple[Any, ...]


class MaterialConversionError(ValueError):
    """`material_conversion_<reason>:<detail>`; the converter adds the material id."""


class Heading(NamedTuple):
    level: int
    inlines: tuple[Inline, ...]
    id: str | None = None


class Paragraph(NamedTuple):
    inlines: tuple[Inline, ...]
    id: str | None = None
    tight: bool = False  # a list item's own text, without a paragraph of its own


class Field(NamedTuple):
    """An email field: from, to, cc, bcc, subject or date."""
    name: str
    inlines: tuple[Inline, ...]
    id: str | None = None


class ListBlock(NamedTuple):
    ordered: bool
    items: tuple[tuple[Any, ...], ...]  # the blocks of each item
    start: int = 1


class Cell(NamedTuple):
    inlines: tuple[Inline, ...]
    header: bool
    id: str | None = None


class Row(NamedTuple):
    cells: tuple[Cell, ...]
    id: str | None = None


class Table(NamedTuple):
    head: Row | None
    rows: tuple[Row, ...]


class Quote(NamedTuple):
    blocks: tuple[Any, ...]


class Code(NamedTuple):
    text: str


class Rule(NamedTuple):
    pass


EMAIL_FIELDS = ("from", "to", "cc", "bcc", "subject", "date")
ID_LENGTH = 64
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("table")
_FIELD_LINE = re.compile(r"(from|to|cc|bcc|subject|date):[ \t]*(.*)", re.IGNORECASE)


class ElementIds:
    """data-ids for an output: authored ids are reserved before any id is generated, so a generated id
    never takes one that a later element keeps. A generated id is `base` cut to fit the 64-character
    data-id limit, then its marker or suffix, so it stays deterministic and valid."""

    def __init__(self, authored: Iterable[str], reserved: Iterable[str] = ()) -> None:
        self.used = set(reserved)
        self.authored = {value for value in authored if _ID.fullmatch(value)} - self.used
        self.counts: dict[tuple[str, str], int] = {}

    def keep(self, authored: str | None, base: str, marker: str) -> str:
        """The authored id, unless it is invalid or taken; else the next numbered id."""
        if authored in self.authored and authored not in self.used:
            self.used.add(authored)
            return authored
        return self.numbered(base, marker)

    def numbered(self, base: str, marker: str) -> str:
        """`<base><marker><n>` with the first free n."""
        while True:
            number = self.counts[(base, marker)] = self.counts.get((base, marker), 0) + 1
            if self._free(candidate := _fitted(base, f"{marker}{number}")):
                return self._use(candidate)

    def named(self, base: str, suffix: str) -> str:
        """`<base><suffix>`, else `<base><suffix>-<n>` with the first free n from 2."""
        candidate, number = _fitted(base, suffix), 1
        while not self._free(candidate):
            number += 1
            candidate = _fitted(base, f"{suffix}-{number}")
        return self._use(candidate)

    def _free(self, candidate: str) -> bool:
        return candidate not in self.used and candidate not in self.authored

    def _use(self, candidate: str) -> str:
        self.used.add(candidate)
        return candidate


def _fitted(base: str, suffix: str) -> str:
    return base[:ID_LENGTH - len(suffix)] + suffix


def authored_ids(blocks: Iterable[Any]) -> list[str]:
    """The ids that document_v1 blocks, rows and cells carry, in document order."""
    ids: list[str] = []
    for block in blocks:
        if isinstance(block, (Heading, Paragraph, Field, Row)) and block.id:
            ids.append(block.id)
        if isinstance(block, ListBlock):
            ids += [identifier for item in block.items for identifier in authored_ids(item)]
        elif isinstance(block, Quote):
            ids += authored_ids(block.blocks)
        elif isinstance(block, Table):
            rows = ((block.head,) if block.head else ()) + block.rows
            ids += authored_ids(rows) + [cell.id for row in rows for cell in row.cells if cell.id]
    return ids


def _unsupported(construct: str) -> MaterialConversionError:
    return MaterialConversionError(f"material_conversion_unsupported:{construct}")


def markdown_blocks(text: str) -> list[Any]:
    blocks, _ = _blocks(_MARKDOWN.parse(text), 0, None)
    return blocks


def markdown_email_blocks(text: str) -> list[Any]:
    """Leading `Field: value` lines (blank lines between them allowed) are the email fields."""
    lines = text.split("\n")
    fields: list[Any] = []
    index = 0
    while index < len(lines):
        match = _FIELD_LINE.fullmatch(lines[index].strip())
        if lines[index].strip() and match is None:
            break
        if match is not None:
            fields.append(Field(match[1].lower(), _text_nodes(match[2].strip())))
        index += 1
    return [*fields, *markdown_blocks("\n".join(lines[index:]))]


def _blocks(tokens: list[Token], index: int, close: str | None) -> tuple[list[Any], int]:
    blocks: list[Any] = []
    while index < len(tokens):
        token = tokens[index]
        kind = token.type
        if kind == close:
            return blocks, index + 1
        if kind == "heading_open":
            blocks.append(Heading(int(token.tag[1]), _inlines(tokens[index + 1])))
            index += 3
        elif kind == "paragraph_open":
            blocks.append(Paragraph(_inlines(tokens[index + 1]), tight=token.hidden))
            index += 3
        elif kind in ("bullet_list_open", "ordered_list_open"):
            items = []
            index += 1
            while tokens[index].type == "list_item_open":
                item, index = _blocks(tokens, index + 1, "list_item_close")
                items.append(tuple(item))
            start = token.attrGet("start")
            blocks.append(ListBlock(kind == "ordered_list_open", tuple(items), int(start) if start else 1))
            index += 1
        elif kind == "blockquote_open":
            inner, index = _blocks(tokens, index + 1, "blockquote_close")
            blocks.append(Quote(tuple(inner)))
        elif kind in ("fence", "code_block"):
            blocks.append(Code(token.content.removesuffix("\n")))
            index += 1
        elif kind == "hr":
            blocks.append(Rule())
            index += 1
        elif kind == "table_open":
            table, index = _table(tokens, index + 1)
            blocks.append(table)
        else:
            raise _unsupported(kind)
    return blocks, index


def _table(tokens: list[Token], index: int) -> tuple[Table, int]:
    head: Row | None = None
    rows: list[Row] = []
    cells: list[Cell] = []
    in_head = False
    while tokens[index].type != "table_close":
        kind = tokens[index].type
        if kind in ("thead_open", "thead_close"):
            in_head = kind == "thead_open"
        elif kind in ("th_open", "td_open"):
            cells.append(Cell(_inlines(tokens[index + 1]), kind == "th_open"))
            index += 1
        elif kind == "tr_close":
            if in_head:
                head = Row(tuple(cells))
            else:
                rows.append(Row(tuple(cells)))
            cells = []
        index += 1
    return Table(head, tuple(rows)), index + 1


def _inlines(token: Token) -> tuple[Inline, ...]:
    stack: list[tuple[str, list[Inline], str | None]] = [("root", [], None)]
    for child in token.children or []:
        kind = child.type
        nodes = stack[-1][1]
        if kind == "text":
            nodes.append(("text", child.content))
        elif kind == "softbreak":
            nodes.append(("text", " "))
        elif kind == "hardbreak":
            nodes.append(("br",))
        elif kind == "code_inline":
            nodes.append(("code", child.content))
        elif kind in ("strong_open", "em_open", "link_open"):
            href = child.attrGet("href")
            stack.append((kind.removesuffix("_open"), [], str(href) if href is not None else None))
        elif kind in ("strong_close", "em_close", "link_close"):
            name, inner, href = stack.pop()
            stack[-1][1].append(("link", href, tuple(inner)) if name == "link" else (name, tuple(inner)))
        else:
            raise _unsupported(kind)
    return tuple(stack[0][1])


def _text_nodes(text: str) -> tuple[Inline, ...]:
    """A newline in document_v1 text is a line break."""
    nodes: list[Inline] = []
    for index, line in enumerate(text.split("\n")):
        if index:
            nodes.append(("br",))
        if line:
            nodes.append(("text", line))
    return tuple(nodes)


def _marked(text: str, marks: list[dict[str, Any]]) -> tuple[Inline, ...]:
    """Bold and italic ranges as nested nodes; document_v1 marks nest and never cross."""
    spans = sorted(((_utf16_index(text, mark["start_utf16"]), _utf16_index(text, mark["end_utf16"]),
                     "strong" if mark["type"] == "bold" else "em") for mark in marks),
                   key=lambda span: (span[0], -span[1]))

    def build(start: int, end: int, inner: list[tuple[int, int, str]]) -> list[Inline]:
        nodes: list[Inline] = []
        cursor, index = start, 0
        while index < len(inner):
            begin, finish, kind = inner[index]
            contained = index + 1
            while contained < len(inner) and inner[contained][1] <= finish:
                contained += 1
            nodes.extend(_text_nodes(text[cursor:begin]))
            nodes.append((kind, tuple(build(begin, finish, inner[index + 1:contained]))))
            cursor, index = finish, contained
        nodes.extend(_text_nodes(text[cursor:end]))
        return nodes

    return tuple(build(0, len(text), spans))


def document_blocks(document: Any) -> tuple[str, list[Any]]:
    """The presentation type and blocks of a document_v1 body; block ids stay with their blocks."""
    try:
        normalized = validate_document_v1(document)
    except CandidateWorkspaceDocumentError as exc:
        raise MaterialConversionError("material_conversion_invalid:document_invalid") from exc
    source = normalized["blocks"]
    blocks: list[Any] = []
    index = 0
    while index < len(source):
        block = source[index]
        kind, attributes, block_id = block["block_type"], block["attributes"], block["block_id"]
        inlines = _marked(block["text"], block["marks"])
        if kind == "list_item":
            end = index
            while end < len(source) and source[end]["block_type"] == kind:
                end += 1
            blocks.extend(_document_lists(source[index:end]))
            index = end
            continue
        if kind == "heading":
            blocks.append(Heading(attributes["level"], inlines, block_id))
        elif kind == "paragraph":
            blocks.append(Paragraph(inlines, block_id))
        elif kind == "email_header":
            blocks.append(Field(attributes["field"], inlines, block_id))
        else:
            blocks.append(Rule())
        index += 1
    return normalized["presentation_type"], blocks


def _document_lists(items: list[dict[str, Any]]) -> list[ListBlock]:
    """Consecutive list items; a deeper level nests under the item before it."""
    lists: list[ListBlock] = []
    stack: list[tuple[int, bool, list[list[Any]]]] = []

    def close() -> None:
        _level, ordered, entries = stack.pop()
        closed = ListBlock(ordered, tuple(tuple(entry) for entry in entries))
        if stack and stack[-1][2]:
            stack[-1][2][-1].append(closed)
        else:
            lists.append(closed)

    for item in items:
        level, ordered = item["attributes"]["level"], item["attributes"]["list_type"] == "ordered"
        while stack and (stack[-1][0] > level or (stack[-1][0] == level and stack[-1][1] != ordered)):
            close()
        if not stack or stack[-1][0] < level:
            stack.append((level, ordered, []))
        stack[-1][2].append([Paragraph(_marked(item["text"], item["marks"]), item["block_id"], tight=True)])
    while stack:
        close()
    return lists
