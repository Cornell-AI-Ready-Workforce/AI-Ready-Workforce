"""Form B surface changes for output_html_v1 and source_html_v1 materials.

Form B (generate_job_materials.py) rotates digits and swaps words. In an HTML
material it changes only reader text: text nodes outside `script`, `style`
and template contents (the title included), and, in a source, the numbers in
data blocks. Element structure, attributes, stylesheets and script code stay
as they are, and the result passes its format's validator. A source gets the
framing paragraph as the first child of `body`; an output gets none, because
an output is the candidate's own file and its text is scored. Callers remove
the source's `source_checked_sha256`, so the pack build check must run again.
"""

from __future__ import annotations

from collections.abc import Callable
import re

from justhtml import Element, JustHTML, Node, Text

from app.core.output_html import parse_output, serialize_output
from app.core.source_html import validate_source_html

HTML_FORMATS = frozenset({"output_html_v1", "source_html_v1"})
_CODE_TAGS = frozenset({"script", "style"})
# A JSON string, or a number split into sign, integer part and the rest.
_JSON_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|(-?)(\d+)((?:\.\d+)?(?:[eE][+-]?\d+)?)')


def form_b_html(content: str, content_mode: str, *, text: Callable[[str], str], digits: Callable[[str], str],
                framing: str) -> str:
    """`text` changes reader text; `digits` changes digits only, for data-block numbers."""
    if content_mode == "output_html_v1":
        return _output(content, text)
    if content_mode == "source_html_v1":
        return _source(content, text, digits, framing)
    raise ValueError(f"form_b_html_format_unsupported:{content_mode}")


def _output(content: str, text: Callable[[str], str]) -> str:
    root = parse_output(content)
    for node in root.iter():
        # A comment's own text is not reader text; the text after it is.
        if isinstance(node.tag, str) and node.tag != "style" and node.text:
            node.text = text(node.text)
        if node.tail:
            node.tail = text(node.tail)
    return serialize_output(root).decode("utf-8")


def _source(content: str, text: Callable[[str], str], digits: Callable[[str], str], framing: str) -> str:
    document = JustHTML(content, sanitize=False, scripting_enabled=True, iframe_srcdoc=True)
    stack: list[Node] = [document.root]
    body = None
    while stack:
        node = stack.pop()
        if isinstance(node, Element) and node.namespace == "html" and node.name == "body":
            body = node
        if isinstance(node, Element) and node.name in _CODE_TAGS:
            if _is_data_block(node):
                for child in node.children:
                    child.data = _JSON_TOKEN.sub(lambda match: _number(match, digits), child.data)
            continue
        if node.name == "#text" and node.data:
            node.data = text(node.data)
        stack.extend(node.children or [])
    if body is None:
        raise ValueError("form_b_source_body_missing")
    paragraph = Element("p", {}, "html")
    paragraph.append_child(Text(framing))
    body.insert_before(paragraph, body.children[0] if body.children else None)
    changed = document.to_html(pretty=False)
    validate_source_html(changed)
    return changed


def _is_data_block(node: Element) -> bool:
    # The contract's selector, as in app.core.source_html.
    attributes = node.attrs or {}
    return (node.name == "script" and attributes.get("data-source-data") is not None
            and (attributes.get("type") or "").lower() == "application/json")


def _number(match: re.Match[str], digits: Callable[[str], str]) -> str:
    sign, integer, rest = match.groups()
    if integer is None:
        return match.group(0)
    # A rotated integer part may start with 0, which JSON does not allow.
    return sign + (digits(integer).lstrip("0") or "0") + digits(rest)
