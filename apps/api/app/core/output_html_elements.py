"""Per-element output_html_v1 checks, run in document order one phase at a time:
elements (forbidden tags, text nesting, attributes, SVG), placement, IDs, charts."""
from __future__ import annotations

import re

from dataclasses import dataclass, field

from app.content.deck_html_rules import (
    _children,
)

from app.core.deck_html import (
    flatten_text,
)

from app.content.output_html_rules import (
    ATTRIBUTES,
    CHART_KINDS,
    CHART_VALUE,
    DOCUMENT_TAGS,
    FLOW_TAGS,
    FORBIDDEN_TAGS,
    ID_PATTERN,
    INLINE_TAGS,
    MAX_ATTRIBUTE_CHARS,
    MAX_CHART_ROWS,
    MAX_TABLE_AREA,
    MAX_SERIES,
    PAINT_ATTRIBUTES,
    SPAN_LIMITS,
    STRUCTURAL_TAGS,
    SVG_ATTRIBUTES,
    SVG_ID_TAGS,
    SVG_TAGS,
    TAG_HINTS,
    TEXT_TAGS,
    _fail,
)

from app.core.output_html_allowlist import (
    element_kind,
)

from app.core.output_html_styles import (
    check_style_attribute,
)


@dataclass
class Context:
    profile: str
    main: object
    fragments: dict[str, str]
    seen: set[str] = field(default_factory=set)
    svg_seen: set[str] = field(default_factory=set)
    # Filled by index() in one pass, so no check walks the ancestors of every node.
    inside_svg: set = field(default_factory=set)
    text_parents: dict = field(default_factory=dict)

    def index(self, root) -> None:
        """Record which elements sit inside an svg and each element's nearest text-element ancestor."""
        stack = [(root, False, None)]
        while stack:
            node, in_svg, text_parent = stack.pop()
            if in_svg:
                self.inside_svg.add(node)
            if text_parent is not None:
                self.text_parents[node] = text_parent
            child_svg = in_svg or node.tag == 'svg'
            child_text = node if node.tag in TEXT_TAGS else text_parent
            stack.extend((child, child_svg, child_text) for child in node if isinstance(child.tag, str))

    @property
    def html_tags(self) -> frozenset[str]:
        tags = DOCUMENT_TAGS | TEXT_TAGS | INLINE_TAGS | STRUCTURAL_TAGS | {'svg'}
        return tags if self.profile == 'deck' else tags - {'aside'}


def _in_svg(node, context: Context) -> bool:
    return node in context.inside_svg


def _text_parent(node, context: Context):
    return context.text_parents.get(node)


def _location(node, context: Context) -> str | None:
    text_parent = _text_parent(node, context)
    return node.get('data-id') or (text_parent.get('data-id') if text_parent is not None else None)


def _slide(node, context: Context) -> bool:
    return context.profile == 'deck' and node.tag == 'section' and node.getparent() is context.main


def _allowed_attributes(node, context: Context) -> set[str]:
    tag, parent = node.tag, node.getparent()
    allowed = {'class', 'style', *ATTRIBUTES.get(tag, ())}
    if context.profile == 'document' and tag == 'p':
        allowed.add('data-meta')
    if tag == 'main':
        allowed.add('data-deck' if context.profile == 'deck' else 'data-doc')
    if _slide(node, context):
        allowed |= {'data-slide', 'data-id', 'data-layout'}
    if context.profile == 'email' and parent is context.main:
        allowed.add({'header': 'data-email', 'section': 'data-body'}.get(tag, 'class'))
    if (context.profile == 'email' and tag == 'p' and parent is not None and parent.tag == 'header'
            and parent.getparent() is context.main):
        allowed.add('data-field')
    return allowed


def check_document_meta(root, profile: str) -> None:
    markers = [node for node in root.iter() if 'data-meta' in node.attrib]
    if not markers:
        return
    node = markers[0]
    previous = node.getprevious()
    while previous is not None and not isinstance(previous.tag, str) and not (previous.tail or '').strip():
        previous = previous.getprevious()
    if (profile != 'document' or len(markers) != 1 or node.tag != 'p'
            or previous is None or previous.tag != 'h1' or (previous.tail or '').strip()):
        _fail('doc_meta', node.get('data-id'), 'data-meta')


def _html_attributes(node, context: Context, element_id: str | None) -> None:
    tag = node.tag
    allowed = _allowed_attributes(node, context)
    for name, value in node.attrib.items():
        if name.startswith('on'):
            _fail('event_attribute', element_id, name)
        if name in ('src', 'srcset'):
            _fail('external_source', element_id, name)
        if name == 'data-id' and name not in allowed:
            _fail('structural_id', element_id, name)
        if name not in allowed:
            _fail('forbidden_attribute', element_id, name, 'data-id' if name == 'id' and tag in TEXT_TAGS else None)
        if name in SPAN_LIMITS and not (re.fullmatch(r'[1-9][0-9]{0,4}', value)
                                        and int(value) <= SPAN_LIMITS[name]):
            _fail('forbidden_attribute', element_id, name)
    if tag == 'a' and not re.match(r'\A(?:https?|mailto):', node.get('href') or '', re.I | re.ASCII):
        _fail('link_href', element_id, 'href', 'https:')
    if tag == 'meta' and (node.get('charset') or '').lower() != 'utf-8':
        _fail('charset', element_id, 'charset', 'utf-8')
    if 'style' in node.attrib:
        check_style_attribute(node.get('style'), kind=element_kind(tag, False), fragments=context.fragments,
                              element_id=element_id)


def _svg_attributes(node, context: Context) -> None:
    for name in node.attrib:
        if name.startswith('on'):
            _fail('event_attribute', None, name)
        if name in ('src', 'srcset'):
            _fail('external_source', None, name)
        if name in PAINT_ATTRIBUTES:
            # Colours come from CSS tokens; var() in presentation attributes is unverified (H10).
            _fail('svg_paint_attribute', None, name, f'style="{name}:var(--chart-1)"')
        if name == 'data-id':
            _fail('structural_id', None, name)
        if (name not in SVG_ATTRIBUTES or (name == 'id' and node.tag not in SVG_ID_TAGS)
                or (name == 'transform' and node.tag == 'svg')):
            # Shapes keep transform; on svg it would move the graphic over text.
            _fail('forbidden_attribute', None, name)
    if 'style' in node.attrib:
        check_style_attribute(node.get('style'), kind=element_kind(node.tag, True), fragments=context.fragments,
                              element_id=None)


def check_element(node, context: Context) -> None:
    tag = node.tag
    in_svg = _in_svg(node, context)
    text_parent = _text_parent(node, context)
    element_id = _location(node, context)
    if tag in FORBIDDEN_TAGS or (tag == 'meta' and 'charset' not in node.attrib):
        _fail('forbidden_element', element_id, tag, TAG_HINTS.get(tag))
    if in_svg and tag not in SVG_TAGS:
        _fail('svg_element', element_id, tag, TAG_HINTS.get(tag))
    if not in_svg and tag not in context.html_tags:
        _fail('forbidden_element', element_id, tag, TAG_HINTS.get(tag))
    if text_parent is not None:
        if tag in TEXT_TAGS | STRUCTURAL_TAGS | SVG_TAGS:
            _fail('content_model', element_id, tag)
        if tag not in INLINE_TAGS:
            _fail('inline_markup', element_id, tag)
        if tag == 'a' and any(parent.tag == 'a' for parent in node.iterancestors()):
            _fail('nested_anchor', element_id, tag)
    for name, value in node.attrib.items():
        if len(value) > MAX_ATTRIBUTE_CHARS:
            _fail('attribute_size', None if in_svg else element_id, name, str(MAX_ATTRIBUTE_CHARS))
    if in_svg or tag == 'svg':
        _svg_attributes(node, context)
        if (tag == 'svg' or 'aria-hidden' in node.attrib) and node.get('aria-hidden') != 'true':
            _fail('svg_element', None, 'aria-hidden', 'aria-hidden="true"')
    else:
        _html_attributes(node, context, element_id)


def _child_tags(parent, context: Context) -> frozenset[str] | None:
    """Allowed element children, or None where another phase owns the check."""
    tag = parent.tag
    if tag == 'svg' or _in_svg(parent, context) or tag in TEXT_TAGS | INLINE_TAGS | {'html', 'head', 'body'}:
        return None
    if parent is context.main:
        return FLOW_TAGS if context.profile == 'document' else None
    if context.profile == 'email' and tag == 'header' and parent.getparent() is context.main:
        return None
    if _slide(parent, context):
        return FLOW_TAGS | {'aside'}
    return {
        'section': FLOW_TAGS, 'div': FLOW_TAGS, 'header': FLOW_TAGS, 'footer': FLOW_TAGS,
        'ul': frozenset({'li'}), 'ol': frozenset({'li'}), 'table': frozenset({'thead', 'tbody', 'tr'}),
        'thead': frozenset({'tr'}), 'tbody': frozenset({'tr'}), 'tr': frozenset({'td', 'th'}),
        'figure': frozenset({'figcaption', 'table', 'svg'}),
    }.get(tag)


def check_placement(node, context: Context) -> None:
    tag, parent = node.tag, node.getparent()
    element_id = _location(node, context)
    in_svg = _in_svg(node, context)
    if tag in INLINE_TAGS and _text_parent(node, context) is None and not in_svg:
        _fail('element_placement', element_id, tag, 'p')
    if context.profile == 'deck' and tag == 'section' and parent is not context.main:
        _fail('slide_structure', element_id, tag)
    allowed = _child_tags(parent, context) if parent is not None else None
    if allowed is not None and tag not in allowed:
        _fail('content_model', element_id, tag)
    if tag == 'table' and any(child.tag == 'thead' for child in _children(node)[1:]):
        _fail('content_model', element_id, 'thead')
    if tag == 'figure':
        expected = 'table' if 'data-chart' in node.attrib else 'svg'
        if sorted(child.tag for child in _children(node)) != sorted(['figcaption', expected]):
            _fail('content_model', element_id, tag, f'figcaption, {expected}')
    if tag == 'aside' and 'data-notes' not in node.attrib:
        _fail('notes_marker', element_id, 'data-notes')
    if _slide(node, context) and sum(child.tag == 'aside' for child in _children(node)) > 1:
        _fail('notes_count', element_id, 'aside')
    if tag not in TEXT_TAGS | INLINE_TAGS | {'title', 'style'}:
        if (node.text or '').strip() or any((child.tail or '').strip() for child in node):
            _fail('element_placement', element_id, None, 'p')


def check_ids(node, context: Context) -> None:
    tag = node.tag
    if tag in TEXT_TAGS or tag == 'tr' or _slide(node, context):
        own_id = node.get('data-id')
        if own_id is None:
            _fail('missing_id', _location(node, context), tag)
        if not ID_PATTERN.fullmatch(own_id):
            _fail('invalid_id', None, 'data-id')
        if own_id in context.seen:
            _fail('duplicate_id', own_id, 'data-id')
        context.seen.add(own_id)
    if tag in SVG_ID_TAGS and node.get('id') is not None:
        if not ID_PATTERN.fullmatch(node.get('id')):
            _fail('invalid_id', None, 'id')
        if node.get('id') in context.svg_seen:
            _fail('duplicate_id', None, 'id')
        context.svg_seen.add(node.get('id'))


def row_groups(table) -> list[list]:
    """thead, each tbody, and each run of tr children of table, in document order.
    A rowspan never crosses a group boundary (HTML table model)."""
    groups, run = [], []
    for child in _children(table):
        if child.tag == 'tr':
            run.append(child)
            continue
        if run:
            groups.append(run)
            run = []
        groups.append(_children(child))
    if run:
        groups.append(run)
    return groups


def _span(cell, name: str) -> int:
    # In collect mode an invalid span was already reported; count it as 1 here.
    value = cell.get(name, '1')
    return int(value) if re.fullmatch(r'[1-9][0-9]{0,4}', value) else 1


def check_table(table) -> None:
    area = sum(_span(cell, 'colspan') * min(_span(cell, 'rowspan'), len(group) - index)
               for group in row_groups(table) for index, row in enumerate(group) for cell in _children(row))
    if area > MAX_TABLE_AREA:
        _fail('table_size', None, 'colspan, rowspan', f'{MAX_TABLE_AREA:,} cells')


def check_chart(figure) -> None:
    def fail(rule, node=None, detail=None, hint=None):
        _fail(rule, node.get('data-id') if node is not None else None, detail, hint)

    if figure.get('data-chart') not in CHART_KINDS:
        fail('chart_structure', None, 'data-chart', ', '.join(CHART_KINDS))
    caption, table = _children(figure)
    if caption.tag != 'figcaption':
        fail('chart_structure', None, 'figcaption', 'figcaption')
    for cell in table.iter('td', 'th'):
        if 'colspan' in cell.attrib or 'rowspan' in cell.attrib:
            fail('chart_structure', cell, 'colspan' if 'colspan' in cell.attrib else 'rowspan')
    parts = _children(table)
    if [part.tag for part in parts] != ['thead', 'tbody']:
        fail('chart_structure', None, 'table', 'thead, tbody')
    head_rows, body_rows = _children(parts[0]), _children(parts[1])
    if len(head_rows) != 1 or not body_rows:
        fail('chart_structure', None, 'tr')
    header = _children(head_rows[0])
    if len(header) < 2 or any(cell.tag != 'th' for cell in header):
        fail('chart_structure', head_rows[0], 'th')
    for row in body_rows:
        cells = _children(row)
        if len(cells) != len(header) or any(cell.tag != 'td' for cell in cells):
            fail('chart_structure', row, 'td')
    if len(header) - 1 > MAX_SERIES or len(body_rows) > MAX_CHART_ROWS:
        fail('chart_size', None, None, f'{MAX_SERIES} series, {MAX_CHART_ROWS} rows')
    for row in body_rows:
        for cell in _children(row)[1:]:
            value = flatten_text(cell)
            if value and not CHART_VALUE.fullmatch(value):
                fail('chart_value', cell, None, '1,234.5')
