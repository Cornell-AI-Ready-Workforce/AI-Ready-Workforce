from __future__ import annotations

from collections.abc import Mapping, Sequence

from lxml import etree, html

from app.content.deck_html_rules import (
    MAX_OPS,
    TEXT_TAGS,
    ID_PATTERN,
    FONT_PROPERTIES,
    FONT_TOKEN_PREFIXES,
    OP_FIELDS,
    DeckHTMLValidationError,
    _fail,
    _serialize,
)

from app.core.deck_html import (
    _source_bytes,
    _normalize_tree_controls,
    _parser,
    _SourceGuard,
    _validate_deck,
    _parse_deck,
    flatten_text,
)

from app.core.deck_html_styles import (
    _font_style,
)


def _replace_inline(node, markup: str) -> None:
    element_id = node.get('data-id')
    if not isinstance(markup, str):
        _fail('op_shape', element_id)
    raw = _source_bytes(markup)
    guard = _SourceGuard(element_id)
    guard.feed(markup)
    guard.close()
    try:
        # An explicit wrapper preserves whitespace-only leading text, which
        # lxml.html.fragments_fromstring intentionally discards.
        fragment = html.fromstring(b'<div>' + raw + b'</div>', parser=_parser())
    except (etree.ParserError, etree.XMLSyntaxError, ValueError):
        _fail('inline_markup', element_id)
    _normalize_tree_controls(fragment)
    node.text = fragment.text
    for child in list(node):
        node.remove(child)
    node.extend(list(fragment))


def apply_ops(source: str | bytes, ops: Sequence[Mapping]) -> bytes:
    """Apply one atomic batch on a private tree, reserving deleted IDs until return."""
    if not isinstance(ops, Sequence) or isinstance(ops, (str, bytes)):
        _fail('op_shape')
    if len(ops) > MAX_OPS:
        _fail('op_count')
    root, tokens = _parse_deck(source)
    used_ids = {node.get('data-id') for node in root.iter() if node.get('data-id') is not None}
    for op in ops:
        kind = op.get('kind') if isinstance(op, Mapping) else None
        target_id = op.get('after_id' if kind == 'insert_sibling' else 'id') if isinstance(op, Mapping) else None
        try:
            if not isinstance(kind, str) or kind not in OP_FIELDS or not isinstance(target_id, str):
                _fail('op_shape', target_id if isinstance(target_id, str) else None)
            if not set(op).issubset(OP_FIELDS[kind]) or (kind == 'set_font' and not set(op).intersection(FONT_PROPERTIES)):
                _fail('op_shape', target_id)
            target = next((node for node in root.iter() if node.get('data-id') == target_id), None)
            if target is None:
                _fail('missing_target', target_id)
            if kind in {'set_text', 'set_font'} and target.tag not in TEXT_TAGS:
                _fail('text_target', target_id)
            if kind in {'insert_sibling', 'delete_element'} and target.tag not in {'li', 'p'}:
                _fail('sibling_target', target_id)
            if kind == 'set_text':
                if not isinstance(op.get('expected_text'), str) or 'html' not in op:
                    _fail('op_shape', target_id)
                if op['expected_text'] != flatten_text(target):
                    _fail('expected_text', target_id)
                _replace_inline(target, op['html'])
            elif kind == 'set_font':
                declarations = _font_style(target, tokens)
                for field, property_name in FONT_PROPERTIES.items():
                    if field not in op:
                        continue
                    value = op[field]
                    if value is None:
                        declarations.pop(property_name, None)
                    elif not isinstance(value, str) or value not in tokens:
                        _fail('undeclared_token', target_id)
                    elif not value.startswith(FONT_TOKEN_PREFIXES[property_name]):
                        _fail('font_style', target_id)
                    else:
                        declarations[property_name] = f'var({value})'
                if declarations:
                    target.set('style', ';'.join(f'{name}:{value}' for name, value in declarations.items()))
                else:
                    target.attrib.pop('style', None)
            elif kind == 'insert_sibling':
                new_id = op.get('new_id')
                if not isinstance(new_id, str) or not ID_PATTERN.fullmatch(new_id):
                    _fail('invalid_id', new_id if isinstance(new_id, str) else None)
                if new_id in used_ids:
                    _fail('duplicate_id', new_id)
                new = html.Element(target.tag, {'data-id': new_id})
                _replace_inline(new, op.get('html'))
                # Keep the original tail after the original node; all old bytes
                # remain intact when the new subtree is removed from the output.
                target.addnext(new)
                used_ids.add(new_id)
            else:
                parent = target.getparent()
                if target.tag == 'li' and sum(child.tag == 'li' for child in parent) == 1:
                    _fail('last_list_item', target_id)
                # drop_tree merges the removed element's tail into its previous
                # sibling (or parent.text), preserving all surrounding whitespace.
                target.drop_tree()
        except DeckHTMLValidationError as error:
            raise DeckHTMLValidationError(error.rule, error.element_id, kind if isinstance(kind, str) else None) from None
    _validate_deck(root, tokens)
    return _serialize(root)
