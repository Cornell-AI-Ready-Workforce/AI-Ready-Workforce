"""output_text_v1 extraction and its single Markdown rendering.

The invariant: the rendered page shows the same text, in the same order, as
``render_output_markdown``. The head title and the system-owned email date are
not on the page, so the Markdown leaves them out.
"""
from __future__ import annotations

from typing import Any

from lxml import html

from app.content.deck_html_rules import (
    _children,
)

from app.content.output_html_rules import (
    REQUIRED_EMAIL_FIELDS,
)

from app.core.deck_html import (
    flatten_text,
)

from app.core.output_html_elements import (
    row_groups,
)

HEADINGS = {'h1': 1, 'h2': 2, 'h3': 3, 'h4': 4}
FIELD_LABELS = {'from': 'From', 'to': 'To', 'cc': 'Cc', 'bcc': 'Bcc', 'subject': 'Subject'}


def _text(node) -> dict[str, Any]:
    return {'id': node.get('data-id'), 'text': flatten_text(node)}


def _table(table) -> dict[str, Any]:
    """Rows carry their row group; cells their logical column from the HTML table
    algorithm. colspan is kept; rowspan stops at the end of its row group."""
    rows = []
    for number, group in enumerate(row_groups(table)):
        occupied: set[tuple[int, int]] = set()
        for index, row in enumerate(group):
            cells, column = [], 0
            for cell in _children(row):
                while (index, column) in occupied:
                    column += 1
                colspan = int(cell.get('colspan', '1'))
                rowspan = min(int(cell.get('rowspan', '1')), len(group) - index)
                occupied.update((index + down, column + across) for down in range(1, rowspan)
                                for across in range(colspan))
                cells.append({**_text(cell), 'header': cell.tag == 'th', 'column': column, 'colspan': colspan,
                              'rowspan': rowspan})
                column += colspan
            rows.append({'id': row.get('data-id'), 'group': number, 'cells': cells})
    return {'kind': 'table', 'rows': rows}


def _nodes(container) -> list[dict[str, Any]]:
    """Text nodes in document order; structural wrappers add no node."""
    nodes = []
    for child in _children(container):
        tag = child.tag
        if tag in HEADINGS:
            nodes.append({'kind': 'heading', **_text(child), 'level': HEADINGS[tag]})
        elif tag in ('p', 'blockquote'):
            nodes.append({'kind': 'paragraph' if tag == 'p' else 'quote', **_text(child)})
        elif tag in ('ul', 'ol'):
            nodes.append({'kind': 'list', 'ordered': tag == 'ol',
                          'items': [_text(item) for item in _children(child)]})
        elif tag == 'table':
            nodes.append(_table(child))
        elif tag == 'figure':
            caption = next(node for node in _children(child) if node.tag == 'figcaption')
            if 'data-chart' in child.attrib:
                nodes.append({'kind': 'chart', 'chart': child.get('data-chart'), 'caption': _text(caption),
                              'table': _table(next(child.iter('table')))})
            else:
                nodes.append({'kind': 'figure', 'caption': _text(caption)})
        elif tag in ('div', 'section', 'header', 'footer'):
            nodes.extend(_nodes(child))
    return nodes


def extract_output_text(root: html.HtmlElement) -> dict[str, Any]:
    """Project a validated tree to output_text_v1; each text element appears once."""
    profile = root.get('data-profile')
    main = root.find('body/main')
    title = root.find('head/title')
    fields = None
    if profile == 'email':
        header, body = _children(main)
        fields = [{'name': field.get('data-field'), **_text(field)} for field in _children(header)]
        content = _nodes(body)
    elif profile == 'deck':
        content = []
        for slide in _children(main):
            notes = next((node for node in _children(slide) if node.tag == 'aside'), None)
            content.append({'kind': 'slide', 'number': int(slide.get('data-slide')), 'id': slide.get('data-id'),
                            'layout': slide.get('data-layout'), 'body': _nodes(slide),
                            'notes': _text(notes) if notes is not None else None})
    else:
        content = _nodes(main)
    return {'version': 'output_text_v1', 'profile': profile,
            'title': flatten_text(title) if title is not None else '', 'fields': fields, 'body': content}


def _line(text: str) -> str:
    return text.replace('\n', ' ')


def _render_table(table: dict[str, Any]) -> str | None:
    """A pipe table on logical columns. Spanned and covered positions stay empty; only
    the first row is padded to the table width, so output stays within the span area."""
    rows = table['rows']
    if not rows:
        return None
    covered: dict[int, set[int]] = {}
    grid: list[list[str]] = []
    for index, row in enumerate(rows):
        starts = {cell['column']: cell['text'].replace('\\', '\\\\').replace('|', '\\|').replace('\n', ' ')
                  for cell in row['cells']}
        ends = [cell['column'] + cell['colspan'] for cell in row['cells']] + [
            column + 1 for column in covered.get(index, ())]
        grid.append([starts.get(column, '') for column in range(max(ends, default=0))])
        for cell in row['cells']:
            for down in range(1, cell['rowspan']):
                covered.setdefault(index + down, set()).update(
                    range(cell['column'], cell['column'] + cell['colspan']))
    width = max(len(line) for line in grid)
    grid[0] += [''] * (width - len(grid[0]))
    lines = ['| ' + ' | '.join(line) + ' |' for line in grid]
    lines.insert(1, '| ' + ' | '.join('---' for _ in range(width)) + ' |')
    return '\n'.join(lines)


def _blocks(nodes: list[dict[str, Any]], heading_offset: int = 0) -> list[str]:
    blocks: list[str | None] = []
    for node in nodes:
        kind = node['kind']
        if kind == 'heading':
            level = min(node['level'] + heading_offset, 6)
            blocks.append('#' * level + ' ' + _line(node['text']) if node['text'].strip() else None)
        elif kind == 'paragraph':
            blocks.append(node['text'])
        elif kind == 'quote':
            blocks.append('\n'.join('>' + (' ' + line if line else '') for line in node['text'].split('\n')))
        elif kind == 'list':
            items = []
            for number, item in enumerate(node['items'], 1):
                prefix = f'{number}. ' if node['ordered'] else '- '
                items.append(prefix + item['text'].replace('\n', '\n' + ' ' * len(prefix)))
            blocks.append('\n'.join(items))
        elif kind == 'table':
            blocks.append(_render_table(node))
        elif kind in ('chart', 'figure'):
            blocks.append(node['caption']['text'])
            if kind == 'chart':
                blocks.append(_render_table(node['table']))
        elif kind == 'slide':
            blocks.append(f"## Slide {node['number']}")
            blocks.extend(_blocks(node['body'], 2))
            if node['notes'] is not None and node['notes']['text'].strip():
                blocks.append(f"Notes: {node['notes']['text']}")
    return [block for block in blocks if block is not None and block.strip()]


def render_output_markdown(text: dict[str, Any]) -> str:
    """Format one output_text_v1 object; it never reads the HTML again."""
    blocks = []
    # An empty Cc or Bcc field adds no line; it stays in fields (output-html-v1.md § Profiles).
    fields = [field for field in text['fields'] or []
              if field['name'] in REQUIRED_EMAIL_FIELDS or field['text'].strip()]
    if fields:
        blocks.append('\n'.join(f"{FIELD_LABELS[field['name']]}: {_line(field['text'])}" for field in fields))
    blocks.extend(_blocks(text['body']))
    return '\n\n'.join(blocks)
