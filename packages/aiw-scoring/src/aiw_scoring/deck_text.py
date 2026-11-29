"""Project stored deck HTML into numbered slides without loading styles or resources."""

import difflib
import re
from html.parser import HTMLParser

from aiw_scoring.packet_pictures import CHART_TAGS, Chart, image_line, img_text

TEXT_TAGS = {"h1", "h2", "h3", "p", "li", "td", "th", "figcaption", "aside", "header", "footer"}


class _DeckText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self.in_slide = False
        self.text_tag: str | None = None
        self.parts: list[str] = []
        self.row: list[str] = []
        self.lists: list[int | None] = []
        self.chart: Chart | None = None
        self.captions: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if self.chart is not None:
            self.chart.start(tag)
        elif tag == "section" and "data-slide" in attributes:
            self.in_slide = True
            self.lines.append(f"## Slide {attributes['data-slide']}")
        elif self.in_slide:
            if tag in TEXT_TAGS:
                self.text_tag, self.parts = tag, []
            elif tag == "br" and self.text_tag:
                self.parts.append("\n")
            elif tag == "tr":
                self.row = []
            elif tag in {"ul", "ol"}:
                self.lists.append(0 if tag == "ol" else None)
            elif tag == "figure":
                self.captions = []
            elif tag == "img":
                self.lines.append(image_line(img_text(attrs)))
            elif tag in CHART_TAGS:
                self.chart = Chart(tag, attrs)

    def handle_data(self, data):
        if self.chart is not None:
            self.chart.data(data)
        elif self.text_tag:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if not self.in_slide:
            return
        if self.chart is not None:
            if self.chart.end(tag):
                self.lines.append(self.chart.line())
                self.chart = None
            return
        if tag == self.text_tag:
            text = "".join(self.parts)
            self.text_tag = None
            if tag in {"td", "th"}:
                self.row.append(text.replace("\\", "\\\\").replace("|", "\\|").replace("\n", " "))
                return
            if tag == "figcaption" and self.captions is not None:
                self.captions.append(text)
                return
            if tag in {"h1", "h2", "h3"}:
                text = "### " + text.replace("\n", " ")
            elif tag == "aside":
                text = "Notes: " + text
            elif tag == "li":
                if self.lists[-1] is None:
                    text = "- " + text
                else:
                    self.lists[-1] += 1
                    text = f"{self.lists[-1]}. " + text
            self.lines.extend(text.split("\n"))
        elif tag == "figure" and self.captions is not None:
            self.lines.append(image_line(" ".join(self.captions)))
            self.captions = None
        elif tag == "tr":
            self.lines.extend(("| " + " | ".join(self.row) + " |").split("\n"))
        elif tag in {"ul", "ol"}:
            self.lists.pop()
        elif tag == "section":
            self.in_slide = False

    def close(self):
        super().close()
        # A picture with no end tag still gets its line.
        if self.chart is not None:
            self.lines.append(self.chart.line())
        if self.captions is not None:
            self.lines.append(image_line(" ".join(self.captions)))


def deck_lines(content: str) -> list[str]:
    parser = _DeckText()
    parser.feed(content)
    parser.close()
    if not parser.lines:
        raise ValueError("deck revision has no slides")
    return parser.lines


def deck_diff_lines(before: list[str], after: list[str]) -> list[str]:
    """Diff the whole deck and label each hunk with the slide containing its first edit."""

    def heading(lines, position):
        return next(
            (
                line
                for line in reversed(lines[: position + 1])
                if re.fullmatch(r"## Slide \d+", line)
            ),
            None,
        )

    diff = list(difflib.unified_diff(before, after, lineterm="", n=1))[2:]
    result = []
    for i, line in enumerate(diff):
        hunk = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
        if hunk:
            old_at, new_at = (max(0, int(start) - 1) for start in hunk.groups())
            context = None
            for change in diff[i + 1 :]:
                if change.startswith("@@"):
                    break
                if change.startswith("+"):
                    context = heading(after, new_at)
                    break
                if change.startswith("-"):
                    context = context or heading(after, max(new_at - 1, 0))
                    old_at += 1
                else:
                    old_at += 1
                    new_at += 1
            if context:
                result.append(" " + context)
        result.append(line)
    return result
