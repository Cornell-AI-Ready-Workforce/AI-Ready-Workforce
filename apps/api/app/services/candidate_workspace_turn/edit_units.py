"""Source spans for comparing participant saves with an Assistant proposal."""

from dataclasses import dataclass, field
from html.parser import HTMLParser

from app.content.deck_html_rules import TEXT_TAGS as DECK_TEXT_TAGS
from app.content.output_html_rules import TEXT_TAGS


@dataclass(frozen=True, slots=True)
class EditUnit:
    text: str
    element_id: str | None = None
    # Inserting a sibling takes the indentation of the next element. Show
    # that indentation in conflict context without treating it as an edit.
    indent: str = field(default="", compare=False)
    # Only editable HTML has a body. Structural tags cannot restore a deleted line.
    html_body: str | None = field(default=None, compare=False)

    @property
    def content(self) -> str:
        return (self.text if self.html_body is None else self.html_body).strip()


class _OutputUnits(HTMLParser):
    """Read canonical HTML without reserializing or interpreting comments as tags."""

    def __init__(self, text: str):
        super().__init__()
        self.source = text
        self.line_number = 1
        self.line_start = 0
        self.cursor = 0
        self.versioned: bool | None = None
        self.root_end: int | None = None
        self.owner: tuple[str, int, str | None, int] | None = None
        self.units: list[EditUnit] = []

    def _position(self) -> int:
        # Parser coordinates advance in source order. Never rescan the
        # document prefix to locate the next element.
        line, column = self.getpos()
        while self.line_number < line:
            self.line_start = self.source.index("\n", self.line_start) + 1
            self.line_number += 1
        return self.line_start + column

    def _emit(self, start: int, end: int, element_id: str | None, body: str = "") -> None:
        # Preserve blank lines at deletion sites. Whitespace between tags,
        # including Unicode spaces, never joins two editable elements.
        lines = self.source[self.cursor:start].split("\n")
        indent = lines.pop()
        if lines and not lines[0].strip():
            lines.pop(0)
        if indent.strip():
            lines.append(indent)
            indent = ""
        self.units.extend(EditUnit(line) for line in lines)
        self.units.append(EditUnit(self.source[start:end], element_id, indent, body))
        self.cursor = end

    def handle_data(self, data):
        if self.versioned is None and data.strip():
            self.versioned = False

    def handle_starttag(self, tag, attrs):
        if self.owner or self.versioned is False:
            return
        attributes = dict(attrs)
        if self.versioned is None:
            self.versioned = tag == "html" and (
                attributes.get("data-doc-version") == "1" or attributes.get("data-deck-version") == "1"
            )
            if not self.versioned:
                return
        start = self._position()
        element_id = attributes.get("data-id")
        # Both contracts forbid nested text elements. Retain the exact
        # opening tag, inline runs, comments and close as a single unit.
        if tag in TEXT_TAGS or tag in DECK_TEXT_TAGS:
            self.owner = (tag, start, element_id, start + len(self.get_starttag_text()))
        else:
            self._emit(start, start + len(self.get_starttag_text()), element_id)

    def handle_endtag(self, tag):
        if not self.versioned or (self.owner and self.owner[0] != tag):
            return
        close = self._position()
        _, start, element_id, body_start = self.owner or (tag, close, None, close)
        self._emit(start, self.source.index(">", close) + 1, element_id, self.source[body_start:close])
        self.owner = None
        if tag == "html":
            self.root_end = self.cursor


def edit_units(text: str) -> list[EditUnit]:
    # Older revisions can lack a content mode. Only a versioned document
    # root selects element boundaries, never an example quoted in text.
    if text.lstrip().startswith("<"):
        reader = _OutputUnits(text)
        reader.feed(text)
        reader.close()
        if reader.root_end == len(text.rstrip()):
            return reader.units
    return [EditUnit(line) for line in text.splitlines()]
