"""Atomic output_transaction_v1 batches on a private output_html_v1 tree."""
from __future__ import annotations

from collections.abc import Mapping, Sequence

from lxml import etree, html

from app.content.deck_html_rules import (
    _children,
    _serialize,
)
from app.content.font_families import valid_font_family

from app.core.deck_html import (
    _normalize_tree_controls,
    _parser,
    flatten_text,
)

from app.content.output_html_rules import (
    ID_PATTERN,
    MAX_DEPTH,
    MAX_OPS,
    OP_FIELDS,
    TEXT_TAGS,
    OutputHTMLValidationError,
    _fail,
)

from app.core.output_html import (
    _deck_rules,
    _parse,
    guard_source,
    parse_output,
    source_bytes,
    validate_output,
)

from app.core.output_html_styles import (
    style_declarations,
)

SIBLING_TAGS = frozenset({'p', 'li', 'blockquote'})
FONT_PROPERTIES = {'family': 'font-family', 'size': 'font-size', 'weight': 'font-weight'}


def _replace_inline(node, markup) -> None:
    element_id = node.get('data-id')
    if not isinstance(markup, str):
        _fail('op_shape', element_id)
    raw = source_bytes(markup)
    guard_source(markup, element_id)
    try:
        # A wrapper keeps whitespace-only leading text, which fragment parsing drops.
        fragment = html.fromstring(b'<div>' + raw + b'</div>', parser=_parser())
    except (etree.ParserError, etree.XMLSyntaxError, ValueError):
        _fail('inline_markup', element_id)
    with _deck_rules():
        _normalize_tree_controls(fragment)
    node.text = fragment.text
    for child in list(node):
        node.remove(child)
    node.extend(list(fragment))


def _check_depth(node) -> None:
    """Inline HTML may not nest deeper than the parser reads back; a stored file must parse."""
    stack = [(node, sum(1 for _ in node.iterancestors()) + 1)]
    while stack:
        current, depth = stack.pop()
        if depth > MAX_DEPTH:
            _fail('inline_markup', node.get('data-id'))
        stack.extend((child, depth + 1) for child in current if isinstance(child.tag, str))


def _font_value(field: str, value, element_id: str | None):
    if value is None:
        return None
    if field == 'family':
        if valid_font_family(value):
            return value
        _fail('font_style', element_id, 'family', 'Georgia, serif')
    if not isinstance(value, int) or isinstance(value, bool):
        _fail('font_style', element_id, field)
    if field == 'size' and 10 <= value <= 96:
        return f'{value}px'
    if field == 'weight' and 100 <= value <= 900 and value % 100 == 0:
        return str(value)
    _fail('font_style', element_id, field, '16' if field == 'size' else '400')


def _set_font(target, op) -> None:
    declarations = [[declaration.name, declaration.raw]
                    for declaration in style_declarations(target.get('style', ''), target.get('data-id'))]
    for field, prop in FONT_PROPERTIES.items():
        if field not in op:
            continue
        value = _font_value(field, op[field], target.get('data-id'))
        matches = [entry for entry in declarations if entry[0].lower() == prop]
        if value is not None and matches:
            matches[0][1] = value
            matches = matches[1:]
        elif value is not None:
            declarations.append([prop, value])
        declarations = [entry for entry in declarations if not any(entry is match for match in matches)]
    if declarations:
        target.set('style', ';'.join(f'{name}:{value}' for name, value in declarations))
    else:
        target.attrib.pop('style', None)


def _claim(new_id, used: set[str]) -> str:
    if not isinstance(new_id, str) or not ID_PATTERN.fullmatch(new_id):
        _fail('invalid_id', None, 'id')
    if new_id in used:
        _fail('duplicate_id', new_id, 'id')
    used.add(new_id)
    return new_id


def _body_rows(target):
    """The table and its body rows, or a refusal when row operations do not apply."""
    if target.tag != 'tr' or target.getparent().tag == 'thead':
        _fail('row_target', target.get('data-id'), target.tag, 'tr')
    table = next(parent for parent in target.iterancestors() if parent.tag == 'table')
    for cell in table.iter('td', 'th'):
        for name in ('colspan', 'rowspan'):
            if name in cell.attrib:
                _fail('table_span', target.get('data-id'), name)
    return table, [row for row in table.iter('tr') if row.getparent().tag != 'thead']


def _apply(root, op, target, index: dict, used: set[str]) -> None:
    kind = op['kind']
    target_id = target.get('data-id')
    if kind in ('set_text', 'set_font') and target.tag not in TEXT_TAGS:
        _fail('text_target', target_id, target.tag)
    if kind in ('insert_sibling', 'delete_element') and (target.tag not in SIBLING_TAGS
                                                         or 'data-field' in target.attrib):
        _fail('sibling_target', target_id, target.tag, 'p, li, blockquote')
    if kind == 'set_text':
        if not isinstance(op['expected_text'], str):
            _fail('op_shape', target_id)
        if op['expected_text'] != flatten_text(target):
            _fail('expected_text', target_id)
        _replace_inline(target, op['html'])
        _check_depth(target)
    elif kind == 'set_font':
        _set_font(target, op)
    elif kind == 'insert_sibling':
        new = html.Element(target.tag, {'data-id': _claim(op['id'], used)})
        _replace_inline(new, op['html'])
        # The target keeps its tail, so every original byte stays in place.
        target.addnext(new)
        _check_depth(new)
        index[op['id']] = new
    elif kind == 'insert_row':
        table, _ = _body_rows(target)
        columns = max(len(_children(row)) for row in table.iter('tr'))
        cells = op['cells']
        if not isinstance(cells, list) or not all(isinstance(cell, Mapping) and set(cell) == {'id', 'html'}
                                                  for cell in cells):
            _fail('op_shape', target_id)
        if len(cells) != columns:
            _fail('row_cells', target_id, 'cells', str(columns))
        row = html.Element('tr', {'data-id': _claim(op['id'], used)})
        template = _children(target)
        for position, cell in enumerate(cells):
            tag = template[position].tag if position < len(template) else 'td'
            element = etree.SubElement(row, tag, {'data-id': _claim(cell['id'], used)})
            _replace_inline(element, cell['html'])
            index[cell['id']] = element
        target.addnext(row)
        for cell in row:
            _check_depth(cell)
        index[op['id']] = row
    else:
        parent = target.getparent()
        if kind == 'delete_row':
            # A row in a tbody is the last when its tbody has no other row, so no empty tbody is
            # left; a tr child of table is the last when the table has no other body row.
            rows = _body_rows(target)[1]
            if len(rows if parent.tag == 'table' else _children(parent)) == 1:
                _fail('last_row', target_id, 'tr')
        if target.tag == 'li' and sum(child.tag == 'li' for child in parent) == 1:
            _fail('last_list_item', target_id)
        removed = [node.get('data-id') for node in target.iter() if node.get('data-id') is not None]
        # drop_tree merges the tail into the previous sibling or the parent text.
        target.drop_tree()
        for element_id in removed:
            index.pop(element_id, None)


def apply_ops(source: str | bytes, ops: Sequence[Mapping]) -> bytes:
    """Apply one batch in order; deleted IDs stay reserved until the batch ends."""
    if not isinstance(ops, Sequence) or isinstance(ops, (str, bytes)):
        _fail('op_shape')
    if len(ops) > MAX_OPS:
        _fail('op_count')
    # The result is measured and stored below; the base needs no serialization of its own.
    root = parse_output(source, size_guard=False)
    index = {node.get('data-id'): node for node in root.iter()
             if isinstance(node.tag, str) and node.get('data-id') is not None}
    used = set(index)
    for op in ops:
        kind = op.get('kind') if isinstance(op, Mapping) else None
        target_id = op.get('after_id' if kind in ('insert_sibling', 'insert_row') else 'id') \
            if isinstance(op, Mapping) else None
        try:
            if not isinstance(kind, str) or kind not in OP_FIELDS or not isinstance(target_id, str):
                _fail('op_shape')
            allowed, required = OP_FIELDS[kind]
            if not set(op) <= allowed or not required <= set(op) or (
                    kind == 'set_font' and not set(op) & set(FONT_PROPERTIES)):
                _fail('op_shape', target_id)
            if target_id not in index:
                _fail('unknown_element')
            _apply(root, op, index[target_id], index, used)
        except OutputHTMLValidationError as error:
            error.op_kind = kind if isinstance(kind, str) else None
            raise
    # Validate the edited tree first, so a refused edit (attribute_size, for one) never
    # reaches libxml2's serializer. Then revalidate the stored bytes: what is stored must
    # read back. The one serialization is both the stored body and the size guard's measure.
    validate_output(root, size_guard=False)
    output = _serialize(root)
    _parse(output, serialized=output)
    return output
