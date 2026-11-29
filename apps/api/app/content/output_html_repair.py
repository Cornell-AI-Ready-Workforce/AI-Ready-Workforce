"""Mechanical repairs authorized for inline Assistant output HTML writes."""

from collections import Counter

from app.content.output_html_rules import INLINE_TAGS, TEXT_TAGS

REPAIR_RULES = ('forbidden_element', 'structural_id', 'missing_id', 'content_model')
LIST_TAGS = {'ul', 'ol'}


def repair_counts(counts) -> list[dict]:
    return [{'rule': rule, 'count': counts[rule]} for rule in REPAIR_RULES if counts[rule]]


def _can_lift_list(node) -> bool:
    item = node.getparent()
    if node.tag != 'ul' or item is None or item.tag != 'li':
        return False
    outer = item.getparent()
    if outer is None or outer.tag != 'ul':
        return False
    # Leave lists that would lose attributes or hide another content fault for validation.
    return not node.attrib and not (node.text or '').strip() and all(
        (not isinstance(child.tag, str) or child.tag == 'li') and not (child.tail or '').strip()
        for child in node
    )


def _lift_list(inner) -> None:
    item = inner.getparent()
    previous = inner.getprevious()
    tail = inner.tail
    if tail:
        left = (item.text if previous is None else previous.tail) or ''
        # An inline element directly before the list leaves no text on the left; its content still needs the space.
        if (left or previous is not None) and not left[-1:].isspace() and not tail[0].isspace():
            left += ' '
        if previous is None:
            item.text = left + tail
        else:
            previous.tail = left + tail
    if inner.text:
        item.tail = inner.text + (item.tail or '')
    for child in reversed(list(inner)):
        item.addnext(child)
    item.remove(inner)


def repair_tree(root) -> tuple[list[dict], set[str]]:
    """Return repair counts and generated ids after changing eligible HTML nodes.

    Reserve all existing data-ids and SVG ids before generating repair-N ids. Invalid
    and duplicate ids stay untouched for validation. Preserve stray ids when any
    stylesheet names data-id or contains an escape. Convert code only inside text outside SVG.
    """
    used = {value for node in root.iter() for name in ('data-id', 'id')
            if (value := node.get(name)) is not None}
    main = root.find('body/main')
    deck = root.get('data-profile') == 'deck'
    styles = ((node.text or '').lower() for node in root.iter('style'))
    preserve_ids = any('data-id' in css or '\\' in css for css in styles)
    counts = Counter()
    generated_ids = set()
    nested_lists = []
    number = 0
    stack = [(root, False, None)]
    while stack:
        node, in_svg, ancestor_tag = stack.pop()
        if not isinstance(node.tag, str):
            continue
        in_svg = in_svg or node.tag == 'svg'
        tag = node.tag
        if (tag == 'code' and not in_svg and ancestor_tag in TEXT_TAGS
                and not (preserve_ids and 'data-id' in node.attrib)):
            node.tag = 'span'
            counts['forbidden_element'] += 1
            if node.attrib.pop('data-id', None) is not None:
                counts['structural_id'] += 1
        if not in_svg:
            if tag in LIST_TAGS and _can_lift_list(node):
                nested_lists.append(node)
            needs_id = node.tag in TEXT_TAGS or node.tag == 'tr' or (
                deck and node.tag == 'section' and node.getparent() is main)
            if (not needs_id and node.tag != 'code' and not preserve_ids
                    and node.attrib.pop('data-id', None) is not None):
                counts['structural_id'] += 1
            if needs_id and node.get('data-id') is None:
                while True:
                    number += 1
                    generated = f'repair-{number}'
                    if generated not in used:
                        break
                used.add(generated)
                generated_ids.add(generated)
                node.set('data-id', generated)
                counts['missing_id'] += 1
        if tag not in INLINE_TAGS and tag != 'code':
            ancestor_tag = tag
        stack.extend((child, in_svg, ancestor_tag) for child in reversed(node))
    # Lift descendants first. Lifting right to left keeps multiple lists in source order.
    for inner in reversed(nested_lists):
        _lift_list(inner)
        counts['content_model'] += 1
    return repair_counts(counts), generated_ids
