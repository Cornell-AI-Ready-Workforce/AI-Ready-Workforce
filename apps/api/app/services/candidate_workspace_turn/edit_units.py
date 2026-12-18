"""Source spans for comparing participant saves with an Assistant proposal."""

from dataclasses import dataclass, field
from html.parser import HTMLParser

from app.content.deck_html_rules import TEXT_TAGS as DECK_TEXT_TAGS
from app.content.output_html_rules import TEXT_TAGS


@dataclass(frozen=True, slots=True)
class EditUnit:
    key: str
    # Inserting a sibling takes the indentation of the next element. Show
    # that indentation in conflict context without treating it as an edit.
    indent: str = field(default="", compare=False)
    source: str | None = field(default=None, compare=False)
    structural: bool = field(default=False, compare=False)

    @property
    def text(self) -> str:
        return self.source if self.source is not None else self.key

    @property
    def separator(self) -> bool:
        return not self.text.strip() or self.text in {"</tr>", "</section>"}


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
        self.owner: tuple[str, int] | None = None
        self.units: list[EditUnit] = []

    def _position(self) -> int:
        # Parser coordinates advance in source order. Never rescan the
        # document prefix to locate the next element.
        line, column = self.getpos()
        while self.line_number < line:
            self.line_start = self.source.index("\n", self.line_start) + 1
            self.line_number += 1
        return self.line_start + column

    def _emit(self, start: int, end: int, *, slide: str | None = None) -> None:
        # Whitespace left by a deleted element belongs to the gap. Retain
        # it for display without making a replacement out of the deletion.
        indent = self.source[self.cursor:start].removeprefix("\n")
        if indent.strip():
            self.units.extend(EditUnit(line, structural=True) for line in indent.splitlines())
            indent = ""
        text = self.source[start:end]
        if slide is not None:
            # The deck contract derives this number from the slide's position.
            key = text.replace(f'data-slide="{slide}"', 'data-slide=""', 1)
            self.units.append(EditUnit(key, indent, text, structural=True))
        else:
            self.units.append(EditUnit(text, indent, structural=self.owner is None))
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
        # Both contracts forbid nested text elements. Retain the exact
        # opening tag, inline runs, comments and close as a single unit.
        if tag in TEXT_TAGS or tag in DECK_TEXT_TAGS:
            self.owner = (tag, start)
        else:
            slide = attributes.get("data-slide") if tag == "section" else None
            self._emit(start, start + len(self.get_starttag_text()), slide=slide)

    def handle_endtag(self, tag):
        if not self.versioned or (self.owner and self.owner[0] != tag):
            return
        close = self._position()
        _, start = self.owner or (tag, close)
        self._emit(start, self.source.index(">", close) + 1)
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
