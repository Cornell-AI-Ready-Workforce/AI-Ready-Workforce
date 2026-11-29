"""Validate, extract, and atomically edit the deck_html_v1 file contract.

Trees use lxml's HTML serializer, not XML C14N. Public writes return UTF-8
bytes; callers own persistence and the surrounding artifact transaction.
"""
from __future__ import annotations

from copy import deepcopy

from html import unescape

from html.parser import HTMLParser

import re

from collections.abc import Mapping

from typing import Any

from lxml import etree, html

from app.content.deck_html_rules import (
    MAX_BYTES,
    TEXT_TAGS,
    WRAPPER_TAGS,
    INLINE_TAGS,
    VOID_TAGS,
    FORBIDDEN_TAGS,
    ALLOWED_TAGS,
    LAYOUTS,
    ID_PATTERN,
    ATTRIBUTES,
    CHILD_TAGS,
    _fail,
    _children,
    _serialize,
)

from app.content.control_characters import CONTROL_CHARACTER
from app.core.deck_html_styles import (
    _stylesheet,
    _font_style,
)


def _check_controls(value: str) -> None:
    # Every printable ASCII character is outside the refused ranges.
    if value.isascii() and value.isprintable():
        return
    if CONTROL_CHARACTER.search(value):
        _fail('control_character')


def _source_bytes(source: str | bytes, guard_type: type | None = None) -> bytes:
    """Check encoding, characters and source syntax. output_html_v1 passes its own
    guard subclass; deck_html_v1 always uses _SourceGuard."""
    try:
        raw = source.encode('utf-8') if isinstance(source, str) else source
        if not isinstance(raw, bytes):
            _fail('html_input')
        decoded = raw.decode('utf-8')
    except UnicodeError:
        _fail('utf8')
    _check_controls(decoded)
    # Decode once with context for emoji selectors; preserve numeric controls
    # that html.unescape would discard before lxml can see them.
    def decode_reference(reference):
        spelling = reference[0]
        if not spelling.startswith('&#'):
            return unescape(spelling)
        digits = spelling[2:].removesuffix(';')
        hexadecimal = digits.lower().startswith('x')
        digits = (digits[1:] if hexadecimal else digits).lstrip('0') or '0'
        if len(digits) > (6 if hexadecimal else 7):
            return spelling
        codepoint = int(digits, 16 if hexadecimal else 10)
        return chr(codepoint) if codepoint <= 0x10ffff else spelling

    _check_controls(re.sub(r'&#(?:x[0-9a-f]+|[0-9]+);?|&[a-z][a-z0-9]+;?',
                           decode_reference, decoded, flags=re.I))
    # Check source syntax before libxml without changing later DOM-rule precedence.
    guard = (guard_type or _SourceGuard)(syntax_only=True)
    guard.feed(decoded)
    guard.close()
    return raw


def _normalize_tree_controls(root) -> None:
    # Named references decode during parsing; inspect their resulting values too.
    for node in root.iter():
        for value in (node.text, node.tail, *node.attrib.values()):
            if value:
                _check_controls(value)


def _parser():
    return html.HTMLParser(encoding='utf-8', no_network=True, recover=False)


def _check_attributes(tag: str, attrs: Mapping, element_id: str | None) -> None:
    if tag in FORBIDDEN_TAGS or (tag == 'meta' and 'charset' not in attrs):
        _fail('forbidden_element', element_id)
    if tag not in ALLOWED_TAGS:
        _fail('forbidden_element', element_id)
    if tag in WRAPPER_TAGS and 'data-id' in attrs:
        _fail('structural_id', element_id)
    for name in attrs:
        if name.startswith('on'):
            _fail('event_attribute', element_id)
        if name in {'src', 'srcset'}:
            _fail('external_source', element_id)
        if name == 'style' and tag not in TEXT_TAGS:
            _fail('style_on_non_text', element_id)
        if name != 'class' and name not in ATTRIBUTES.get(tag, set()):
            _fail('forbidden_attribute', element_id)
    if tag == 'a' and not re.match(r'\A(?:https?|mailto):', attrs.get('href') or '', re.I | re.ASCII):
        _fail('link_href', element_id)
    if tag == 'meta' and (attrs.get('charset') or '').lower() != 'utf-8':
        _fail('charset', element_id)


class _SourceGuard(HTMLParser):
    """Catch forbidden source tags/attributes that libxml may discard in repair.

    Inline payloads need a source allowlist too: fragment parsing can discard
    html/head/body wrappers. The document's placement rules are checked on its DOM.
    """

    def __init__(self, inline_id: str | None = None, *, syntax_only: bool = False):
        super().__init__(convert_charrefs=True)
        self.inline_id = inline_id
        self.syntax_only = syntax_only
        self.title_seen = False
        self.stack: list[tuple[str, str | None]] = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        element_id = self.inline_id or attributes.get('data-id')
        if tag == 'title':
            if self.title_seen or not self.stack or self.stack[-1][0] != 'head':
                _fail('html_input', element_id)
            self.title_seen = True
        if not self.syntax_only:
            if tag == 'a' and any(parent == 'a' for parent, _ in self.stack):
                parent_id = next((value for _, value in reversed(self.stack) if value), None)
                _fail('nested_anchor', element_id or parent_id)
            if tag in FORBIDDEN_TAGS:
                _fail('forbidden_element', element_id)
            if self.inline_id is not None and tag not in INLINE_TAGS:
                _fail('inline_markup', element_id)
            _check_attributes(tag, attributes, element_id)
            if len(attributes) != len(attrs):
                _fail('duplicate_attribute', element_id)
        if tag not in VOID_TAGS:
            self.stack.append((tag, element_id))

    def handle_startendtag(self, tag, attrs):
        if tag not in VOID_TAGS:
            _fail('html_input', self.inline_id or dict(attrs).get('data-id'))
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if self.inline_id is not None and tag not in INLINE_TAGS:
            _fail('inline_markup', self.inline_id)
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_decl(self, decl):
        if self.inline_id is not None:
            _fail('inline_markup', self.inline_id)

    def handle_pi(self, data):
        if not self.syntax_only:
            _fail('html_input', self.inline_id)


def _validate_deck(root: html.HtmlElement, tokens: set[str] | None = None) -> set[str]:
    for sibling in (*root.itersiblings(preceding=True), *root.itersiblings()):
        if not isinstance(sibling, etree._Comment) or (sibling.tail or '').strip():
            _fail('document_siblings')
    if (root.tail or '').strip():
        _fail('document_siblings')
    for node in root.iter():
        for value in (node.text, node.tail, *node.attrib.values()):
            if value:
                _check_controls(value)
    mains = list(root.iter('main'))
    if len(mains) != 1 or 'data-deck' not in mains[0].attrib:
        _fail('deck_root')
    main = mains[0]
    slides = _children(main)
    if not slides:
        _fail('slide_structure')
    for number, slide in enumerate(slides, 1):
        if slide.tag != 'section':
            _fail('content_model', slide.get('data-id'))
        if 'data-slide' not in slide.attrib:
            _fail('slide_structure', slide.get('data-id'))
        if slide.get('data-slide') != str(number):
            _fail('slide_sequence', slide.get('data-id'))
    if tokens is None:
        tokens = _stylesheet(root)
    seen = set()
    for node in root.iter():
        if not isinstance(node.tag, str):
            if not isinstance(node, etree._Comment):
                _fail('html_input')
            continue
        tag = node.tag
        text_ancestors = [parent for parent in node.iterancestors() if parent.tag in TEXT_TAGS]
        element_id = node.get('data-id') or (text_ancestors[0].get('data-id') if text_ancestors else None)
        if tag in FORBIDDEN_TAGS:
            _fail('forbidden_element', element_id)
        if text_ancestors and tag in TEXT_TAGS | WRAPPER_TAGS:
            _fail('content_model', element_id)
        if text_ancestors and tag not in INLINE_TAGS:
            _fail('inline_markup', element_id)
        if tag == 'a' and any(parent.tag == 'a' for parent in node.iterancestors()):
            _fail('nested_anchor', element_id)
        _check_attributes(tag, node.attrib, element_id)
        parent = node.getparent()
        if tag == 'section' and parent is not main:
            _fail('slide_structure', element_id)
        if tag in TEXT_TAGS | WRAPPER_TAGS and not any(ancestor.tag == 'section' for ancestor in node.iterancestors()):
            _fail('element_placement', element_id)
        if tag in INLINE_TAGS and not text_ancestors:
            _fail('element_placement', element_id)
        if parent is not None and parent.tag in CHILD_TAGS and tag not in CHILD_TAGS[parent.tag]:
            _fail('content_model', element_id)
        if tag == 'table' and any(child.tag == 'thead' for child in _children(node)[1:]):
            _fail('content_model', element_id)
        if tag in TEXT_TAGS or tag == 'section':
            own_id = node.get('data-id')
            if own_id is None:
                _fail('missing_id')
            if not ID_PATTERN.fullmatch(own_id):
                _fail('invalid_id', own_id)
            if own_id in seen:
                _fail('duplicate_id', own_id)
            seen.add(own_id)
        if tag == 'section':
            if node.get('data-layout') is not None and node.get('data-layout') not in LAYOUTS:
                _fail('slide_layout', element_id)
            if len(list(node.iter('aside'))) > 1:
                _fail('notes_count', element_id)
        if tag == 'aside' and 'data-notes' not in node.attrib:
            _fail('notes_marker', element_id)
        if 'style' in node.attrib:
            _font_style(node, tokens)
        if tag not in TEXT_TAGS | INLINE_TAGS | {'title', 'style'}:
            if (node.text or '').strip() or any((child.tail or '').strip() for child in node):
                _fail('element_placement', element_id)
    if root.tag != 'html' or [node.tag for node in _children(root)] != ['head', 'body']:
        _fail('document_structure')
    head, body = _children(root)
    if _children(body) != [main]:
        _fail('deck_root')
    if sorted(node.tag for node in _children(head)) != ['meta', 'style', 'title']:
        _fail('head_structure')
    if any(node.getparent() is not head for tag in ('meta', 'title', 'style') for node in root.iter(tag)):
        _fail('head_structure')
    if root.get('data-deck-version') not in (None, '1'):
        _fail('deck_version')
    # The 32,768-byte limit measures canonical UTF-8 serialization, not input HTML.
    # The browser and shared parity corpus must measure these same bytes.
    if len(_serialize(deepcopy(root))) > MAX_BYTES:
        _fail('file_size')
    return tokens


def validate_deck(root: html.HtmlElement) -> None:
    """Validate the whole DOM and the size of its canonical representation."""
    _validate_deck(root)


def _parse_deck(source: str | bytes, *, stamp_missing_ids: bool = False) -> tuple[html.HtmlElement, set[str]]:
    raw = _source_bytes(source)
    try:
        root = html.document_fromstring(raw, parser=_parser())
    except (etree.ParserError, etree.XMLSyntaxError, ValueError):
        # Repeat the source check on parser failure so a forbidden void tag
        # with an end tag still reports its contract rule, not a parser error.
        guard = _SourceGuard()
        guard.feed(raw.decode('utf-8'))
        guard.close()
        _fail('html_input')
    _normalize_tree_controls(root)
    if stamp_missing_ids:
        for number, slide in enumerate(root.iter('section'), 1):
            if 'data-id' not in slide.attrib:
                slide.set('data-id', f's{number}')
            elements = (node for node in slide.iterdescendants() if node.tag in TEXT_TAGS)
            for index, node in enumerate(elements, 1):
                if 'data-id' not in node.attrib:
                    node.set('data-id', f's{number}-e{index}')
    tokens = _validate_deck(root)
    guard = _SourceGuard()
    guard.feed(raw.decode('utf-8'))
    guard.close()
    return root, tokens


def parse_deck(source: str | bytes) -> html.HtmlElement:
    """Parse UTF-8 HTML and refuse any contract violation before returning a tree."""
    return _parse_deck(source)[0]


def serialize_deck(root: html.HtmlElement) -> bytes:
    validate_deck(root)
    return _serialize(root)


def canonicalize_deck(source: str | bytes) -> bytes:
    return _serialize(parse_deck(source))


def canonicalize_authored_deck(source: str | bytes) -> bytes:
    """Stamp absent IDs by slide/text order within one material, then validate."""
    return _serialize(_parse_deck(source, stamp_missing_ids=True)[0])


def enforce_element_scope(before: str, after: str, element_ids: set[str]) -> None:
    """Refuse any change outside the request's bound deck elements."""
    def outside(source):
        root = parse_deck(source)
        for element_id in sorted(element_ids):
            target = next((node for node in root.iter() if node.get('data-id') == element_id), None)
            if target is None or target.tag not in TEXT_TAGS:
                _fail('element_scope', element_id)
            # The tail belongs to the parent, so it remains part of the comparison.
            replacement = html.Element(target.tag, {name: value for name, value in target.attrib.items() if name != 'style'})
            replacement.tail = target.tail
            target.getparent().replace(target, replacement)
        return _serialize(root)

    if outside(before) != outside(after):
        _fail('element_scope')


def flatten_text(node: html.HtmlElement) -> str:
    """Flatten descendant text, preserving whitespace and treating br as newline."""
    parts = [node.text or '']
    for child in node:
        if isinstance(child.tag, str):
            parts.append('\n' if child.tag == 'br' else flatten_text(child))
        parts.append(child.tail or '')
    return ''.join(parts)


def extract_deck_text(root: html.HtmlElement) -> dict:
    """Extract stored text independently of renderability; callers validate writes."""
    slides = []
    for number, slide in enumerate(root.iter('section'), 1):
        elements = [node for node in slide.iterdescendants() if node.tag in TEXT_TAGS and node.tag != 'aside']
        headings = [node for node in elements if node.tag in {'h1', 'h2', 'h3'}]
        notes = next(slide.iter('aside'), None)
        slides.append({
            'number': int(slide.get('data-slide')) if (slide.get('data-slide') or '').isdigit() else number,
            'id': slide.get('data-id'), 'layout': slide.get('data-layout'),
            'title': flatten_text(headings[0]) if headings else None,
            'elements': [{'id': node.get('data-id'), 'tag': node.tag, 'text': flatten_text(node)} for node in elements],
            'notes': flatten_text(notes) if notes is not None else None,
        })
    title = root.find('head/title')
    return {'version': 'deck_text_v1', 'title': flatten_text(title) if title is not None else '', 'slides': slides}


def deck_html_to_markdown(source: str | bytes) -> str:
    """Project every text element for search, shell snapshots, and evidence."""
    root = parse_deck(source)
    return render_deck_text(root, extract_deck_text(root))


def render_deck_text(root: html.HtmlElement, extracted: dict) -> str:
    """Format the single extraction; the tree supplies only list/table grouping."""
    slides = []
    for slide, slide_text in zip(root.iter('section'), extracted['slides'], strict=True):
        elements = [node for node in slide.iterdescendants() if node.tag in TEXT_TAGS]
        text_by_node = dict(zip(
            (node for node in elements if node.tag != 'aside'),
            (item['text'] for item in slide_text['elements']), strict=True,
        ))
        title = next((node for node in elements if node.tag in {'h1', 'h2', 'h3'}), None)
        heading = f"## Slide {slide_text['number']}"
        if title is not None:
            heading += ': ' + text_by_node[title].replace('\n', ' ')
        blocks = [heading]
        group = None
        row = None
        notes = None
        list_number = 0
        for node in elements:
            if node is title:
                continue
            text = slide_text['notes'] if node.tag == 'aside' else text_by_node[node]
            parent = node.getparent()
            if node.tag == 'aside':
                notes = text
            elif node.tag in {'td', 'th'}:
                table = next((ancestor for ancestor in node.iterancestors() if ancestor.tag == 'table'), parent)
                value = text.replace('\\', '\\\\').replace('|', '\\|').replace('\n', ' ')
                if table is not group:
                    blocks.append([])
                    group = table
                if parent is not row:
                    blocks[-1].append([])
                    row = parent
                blocks[-1][-1].append(value)
            elif node.tag == 'li':
                list_number = list_number + 1 if group is parent else 1
                prefix = f'{list_number}. ' if parent.tag == 'ol' else '- '
                item = prefix + text.replace('\n', '\n' + ' ' * len(prefix))
                if group is parent:
                    blocks[-1] += '\n' + item
                else:
                    blocks.append(item)
                    group = parent
            else:
                blocks.append('### ' + text.replace('\n', ' ') if node.tag in {'h1', 'h2', 'h3'} else text)
                group = None
        for index, block in enumerate(blocks):
            if isinstance(block, list):
                rows = ['| ' + ' | '.join(cells) + ' |' for cells in block]
                rows.insert(1, '| ' + ' | '.join('---' for _ in block[0]) + ' |')
                blocks[index] = '\n'.join(rows)
        if notes is not None:
            blocks.append(f'Notes: {notes}')
        slides.append('\n\n'.join(blocks))
    return '\n\n'.join(slides)


def canonicalize_artifact_content(content: Any, metadata: Mapping | None) -> Any:
    """Enforce the deck contract whenever a marked artifact is written."""
    if (metadata or {}).get('content_mode') == 'deck_html_v1':
        return canonicalize_deck(content).decode('utf-8')
    return content
