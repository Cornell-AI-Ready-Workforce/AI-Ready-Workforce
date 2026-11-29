"""Charts and images in a revision as marked packet lines (S11 Goal 3).

One marker form everywhere: "[Image: <alt text or caption>]" for an image and
"[Chart: <title>] <text>; <text>" for a chart, with the chart's own text in order.
A picture with no text still gets a line, so the judge knows it is there.
"""

from html.parser import HTMLParser

HTML_SUFFIXES = (".html", ".htm")
CHART_TAGS = frozenset({"svg", "canvas"})
UNREAD_TAGS = frozenset({"style", "script"})


def _words(text: str | None) -> str:
    return " ".join((text or "").split())


def image_line(text: str) -> str:
    """The line of an image (an <img> or a deck <figure>) with its alt text or caption."""
    return f"[Image: {_words(text) or 'no text'}]"


def img_text(attrs: list[tuple[str, str | None]]) -> str:
    """The alt text of an <img>, else its aria-label."""
    attributes = dict(attrs)
    return _words(attributes.get("alt")) or _words(attributes.get("aria-label"))


class Chart:
    """One open <svg> or <canvas>: it keeps the chart's text until its own end tag.

    The title is the aria-label, else the first <title> text. The data points are the
    other texts in the chart, in order, except <style> and <script> text.
    """

    def __init__(self, tag: str, attrs: list[tuple[str, str | None]]):
        self.tag, self.label = tag, _words(dict(attrs).get("aria-label"))
        self.stack: list[str] = [tag]
        self.parts: list[str] = []
        self.texts: list[tuple[str, str]] = []

    def _flush(self) -> None:
        text = _words("".join(self.parts))
        if text:
            self.texts.append((self.stack[-1], text))
        self.parts = []

    def start(self, tag: str) -> None:
        self._flush()
        self.stack.append(tag)

    def data(self, text: str) -> None:
        if self.stack[-1] not in UNREAD_TAGS:
            self.parts.append(text)

    def end(self, tag: str) -> bool:
        """Close ``tag``; True when this closes the chart itself."""
        self._flush()
        if tag in self.stack:
            del self.stack[len(self.stack) - 1 - self.stack[::-1].index(tag) :]
        return not self.stack

    def line(self) -> str:
        # An unclosed chart still holds the text after its last tag.
        self._flush()
        first = next((i for i, (tag, _) in enumerate(self.texts) if tag == "title"), None)
        title = self.label or ("" if first is None else self.texts[first][1])
        # The first <title> names the chart: it is not a point when it is the title or
        # repeats the aria-label. The text of every other element stays a point.
        named = first is not None and self.texts[first][1] == title
        points = [text for i, (_, text) in enumerate(self.texts) if not (named and i == first)]
        if not title and not points:
            return "[Chart: no text]"
        head = f"[Chart: {title or 'no title'}]"
        return f"{head} {'; '.join(points)}" if points else head


class _Pictures(HTMLParser):
    """The span and the marked line of each top-level <img>, <svg> and <canvas>."""

    def __init__(self, content: str):
        super().__init__(convert_charrefs=True)
        self.content = content
        self.starts = [0]
        for line in content.split("\n")[:-1]:
            self.starts.append(self.starts[-1] + len(line) + 1)
        self.spans: list[tuple[int, int, str]] = []
        self.chart: Chart | None = None
        self.chart_start = 0

    def _at(self) -> int:
        line, column = self.getpos()
        return self.starts[line - 1] + column

    def _tag_span(self, line: str) -> None:
        start = self._at()
        self.spans.append((start, start + len(self.get_starttag_text() or ""), line))

    def handle_starttag(self, tag, attrs):
        if self.chart is not None:
            self.chart.start(tag)
        elif tag == "img":
            self._tag_span(image_line(img_text(attrs)))
        elif tag in CHART_TAGS:
            self.chart, self.chart_start = Chart(tag, attrs), self._at()

    def handle_startendtag(self, tag, attrs):
        if self.chart is None and tag in CHART_TAGS:
            self._tag_span(Chart(tag, attrs).line())
        else:
            self.handle_starttag(tag, attrs)
            if self.chart is not None:
                self.chart.end(tag)

    def handle_data(self, data):
        if self.chart is not None:
            self.chart.data(data)

    def handle_endtag(self, tag):
        if self.chart is not None and self.chart.end(tag):
            close = self.content.find(">", self._at())
            end = len(self.content) if close < 0 else close + 1
            self.spans.append((self.chart_start, end, self.chart.line()))
            self.chart = None

    def close(self):
        super().close()
        if self.chart is not None:
            # A chart with no end tag runs to the end of the file.
            self.spans.append((self.chart_start, len(self.content), self.chart.line()))
            self.chart = None


def _first_line_has_text(text: str) -> bool:
    return bool(text.split("\n", 1)[0].strip())


def text_lines(content: str, metadata: dict | None) -> list[str]:
    """Plain lines of a text revision; in an .html or .htm file each picture is a marked line.

    The rest of the file stays as raw lines. A marked line starts a new line when other
    text shares its line.
    """
    path = str((metadata or {}).get("path") or "").strip().lower()
    if not path.endswith(HTML_SUFFIXES):
        return content.split("\n")
    parser = _Pictures(content)
    parser.feed(content)
    parser.close()
    out, cursor = "", 0
    for start, end, line in parser.spans:
        raw = content[cursor:start]
        if cursor and _first_line_has_text(raw):
            out += "\n"
        out += raw
        if out[out.rfind("\n") + 1 :].strip():
            out += "\n"
        out, cursor = out + line, end
    tail = content[cursor:]
    if cursor and _first_line_has_text(tail):
        out += "\n"
    return (out + tail).split("\n")
