"""Element scope for Assistant changes to output_html_v1 files, as for decks (deck_html.enforce_element_scope)."""
from __future__ import annotations

from lxml import html

from app.content.deck_html_rules import _serialize
from app.content.output_html_rules import TEXT_TAGS, _fail
from app.core.output_html import parse_output


def enforce_element_scope(before: str, after: str, element_ids: set[str]) -> None:
    """Refuse any change outside the request's bound text elements; their own style may change."""
    def outside(source: str) -> bytes:
        root = parse_output(source)
        for element_id in sorted(element_ids):
            target = next((node for node in root.iter()
                           if isinstance(node.tag, str) and node.get('data-id') == element_id), None)
            if target is None or target.tag not in TEXT_TAGS:
                _fail('element_scope', element_id)
            # The tail belongs to the parent, so it remains part of the comparison.
            replacement = html.Element(target.tag, {name: value for name, value in target.attrib.items()
                                                    if name != 'style'})
            replacement.tail = target.tail
            target.getparent().replace(target, replacement)
        return _serialize(root)

    if outside(before) != outside(after):
        _fail('element_scope')
