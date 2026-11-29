"""Validate and canonicalize the output_html_v1 file contract.

The deck_html_v1 character rules, lxml parser and canonical serialization apply
unchanged; element, profile, SVG, chart and CSS policy belong to this format.
Refusal precedence: root and profile structure, the stylesheet, document-order
element checks (forbidden elements, text nesting, attributes, SVG), placement,
IDs, charts, then the size guard.
"""
from __future__ import annotations

from collections import Counter

from contextlib import contextmanager

from copy import deepcopy

from html.parser import HTMLParser

from lxml import etree, html

from app.content.deck_html_rules import (
    VOID_TAGS,
    DeckHTMLValidationError,
    _children,
    _serialize,
)

from app.core.deck_html import (
    _SourceGuard as _DeckSourceGuard,
    _check_controls,
    _normalize_tree_controls,
    _parser,
    _source_bytes,
)

from app.content.output_html_rules import (
    EMAIL_FIELDS,
    FORBIDDEN_TAGS,
    INLINE_TAGS,
    LAYOUTS,
    MAX_BYTES,
    PROFILES,
    REQUIRED_EMAIL_FIELDS,
    SVG_ID_TAGS,
    SVG_SELF_CLOSING,
    TAG_HINTS,
    Checks,
    OutputHTMLValidationError,
    _fail,
)

from app.core.output_html_elements import (
    check_document_meta,
    Context,
    check_chart,
    check_table,
    check_element,
    check_ids,
    check_placement,
)

from app.core.output_html_styles import (
    check_stylesheet,
)
from app.content.output_html_repair import repair_tree


def _close(stack: list[tuple[str, str | None]], open_tags: Counter, tag: str) -> None:
    """Close the innermost open `tag` and everything above it, as the deck guards do.

    A tag that is not open is never searched for, and each entry is removed once, so
    deep nesting stays linear."""
    if not open_tags[tag]:
        return
    index = len(stack) - 1
    while stack[index][0] != tag:
        index -= 1
    for name, _ in stack[index:]:
        open_tags[name] -= 1
    del stack[index:]


class _SyntaxGuard(_DeckSourceGuard):
    """The deck syntax guard, except that SVG shapes may self-close inside svg (H24).
    It counts open tags, so its stack searches stay linear (the deck guard is frozen)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.open_tags: Counter = Counter()

    def handle_starttag(self, tag, attrs):
        depth = len(self.stack)
        super().handle_starttag(tag, attrs)
        if len(self.stack) > depth:
            self.open_tags[tag] += 1

    def handle_startendtag(self, tag, attrs):
        if tag in SVG_SELF_CLOSING and self.open_tags['svg']:
            return
        super().handle_startendtag(tag, attrs)

    def handle_endtag(self, tag):
        # _source_bytes builds this guard with syntax_only=True and no inline ID, so the
        # deck end-tag handler only searches the stack.
        _close(self.stack, self.open_tags, tag)


def source_bytes(source: str | bytes) -> bytes:
    """The deck_html_v1 character and source-syntax checks with the SVG widening."""
    with _deck_rules():
        return _source_bytes(source, _SyntaxGuard)


@contextmanager
def _deck_rules():
    """Report the shared deck character and parser rules as output refusals."""
    try:
        yield
    except DeckHTMLValidationError as error:
        raise OutputHTMLValidationError(error.rule, error.element_id) from None


class _SourceGuard(HTMLParser):
    """Catch source constructs that parser repair would hide: nested anchors,
    forbidden tags and repeated attributes. Inline payloads refuse every
    non-inline tag. Separate from the frozen deck guard, whose allowlists differ."""

    def __init__(self, inline_id: str | None = None):
        super().__init__(convert_charrefs=True)
        self.inline_id = inline_id
        self.stack: list[tuple[str, str | None]] = []
        self.open_tags: Counter = Counter()

    def handle_starttag(self, tag, attrs):
        element_id = self.inline_id or dict(attrs).get('data-id')
        if tag == 'a' and self.open_tags['a']:
            parent_id = next((value for _, value in reversed(self.stack) if value), None)
            _fail('nested_anchor', element_id or parent_id, 'a')
        if tag in FORBIDDEN_TAGS:
            _fail('forbidden_element', element_id, tag, TAG_HINTS.get(tag))
        if self.inline_id is not None and tag not in INLINE_TAGS:
            _fail('inline_markup', element_id, tag)
        if len(dict(attrs)) != len(attrs):
            _fail('duplicate_attribute', element_id)
        if tag not in VOID_TAGS:
            self.stack.append((tag, element_id))
            self.open_tags[tag] += 1

    def handle_startendtag(self, tag, attrs):
        in_svg = bool(self.open_tags['svg'])
        if tag not in VOID_TAGS and not (tag in SVG_SELF_CLOSING and in_svg):
            _fail('html_input', self.inline_id or dict(attrs).get('data-id'))
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.stack.pop()
            self.open_tags[tag] -= 1

    def handle_endtag(self, tag):
        if self.inline_id is not None and tag not in INLINE_TAGS:
            _fail('inline_markup', self.inline_id, tag)
        _close(self.stack, self.open_tags, tag)

    def handle_decl(self, decl):
        if self.inline_id is not None:
            _fail('inline_markup', self.inline_id)

    def handle_pi(self, data):
        _fail('html_input', self.inline_id)


def guard_source(source: str, inline_id: str | None = None) -> None:
    guard = _SourceGuard(inline_id)
    guard.feed(source)
    guard.close()


def _check_email(main) -> None:
    children = _children(main)
    if ([child.tag for child in children] != ['header', 'section'] or 'data-email' not in children[0].attrib
            or 'data-body' not in children[1].attrib):
        _fail('email_structure', None, None, 'header[data-email], section[data-body]')
    names = []
    for field in _children(children[0]):
        if field.tag != 'p' or field.get('data-field') not in EMAIL_FIELDS:
            _fail('email_structure', field.get('data-id'), field.tag, 'p[data-field]')
        names.append(field.get('data-field'))
    if names != sorted(set(names), key=EMAIL_FIELDS.index) or not REQUIRED_EMAIL_FIELDS <= set(names):
        _fail('email_structure', None, 'data-field', ', '.join(EMAIL_FIELDS))


def _check_slides(main) -> None:
    slides = _children(main)
    if not slides:
        _fail('slide_structure')
    for number, slide in enumerate(slides, 1):
        element_id = slide.get('data-id')
        if slide.tag != 'section':
            _fail('content_model', element_id, slide.tag, 'section')
        if 'data-slide' not in slide.attrib:
            _fail('slide_structure', element_id, 'data-slide')
        if slide.get('data-slide') != str(number):
            _fail('slide_sequence', element_id, 'data-slide', str(number))
        if slide.get('data-layout') is not None and slide.get('data-layout') not in LAYOUTS:
            _fail('slide_layout', element_id, 'data-layout')


def _check_root(root) -> tuple[str, html.HtmlElement]:
    for sibling in (*root.itersiblings(preceding=True), *root.itersiblings()):
        if not isinstance(sibling, etree._Comment) or (sibling.tail or '').strip():
            _fail('document_siblings')
    if (root.tail or '').strip():
        _fail('document_siblings')
    with _deck_rules():
        for node in root.iter():
            for value in (node.text, node.tail, *node.attrib.values()):
                if value:
                    _check_controls(value)
    if root.tag != 'html' or [node.tag for node in _children(root)] != ['head', 'body']:
        _fail('document_structure')
    if root.get('data-doc-version') != '1':
        _fail('doc_version', None, 'data-doc-version', '1')
    profile = root.get('data-profile')
    if profile not in PROFILES:
        _fail('doc_profile', None, 'data-profile', ', '.join(PROFILES))
    head, body = _children(root)
    tags = [node.tag for node in _children(head)]
    if tags.count('style') > 1:
        _fail('style_count', None, 'style')
    if sorted(tag for tag in tags if tag != 'style') != ['meta', 'title']:
        _fail('head_structure')
    for node in root.iter('meta', 'title', 'style'):
        # Elements inside an svg are SVG checks (svg_element), not head structure.
        if node.getparent() is not head and not any(parent.tag == 'svg' for parent in node.iterancestors()):
            _fail('head_structure', None, node.tag)
    if [node.tag for node in _children(body)] != ['main']:
        _fail('doc_root')
    main = _children(body)[0]
    marker, other = ('data-deck', 'data-doc') if profile == 'deck' else ('data-doc', 'data-deck')
    if marker not in main.attrib or other in main.attrib:
        _fail('doc_root')
    if profile == 'email':
        _check_email(main)
    if profile == 'deck':
        _check_slides(main)
    check_document_meta(root, profile)
    return profile, main


def validate_output(root: html.HtmlElement, *, collect: bool = False, size_guard: bool = True,
                    serialized: bytes | None = None) -> bytes | None:
    """Validate a tree and return the canonical bytes the size guard measured.

    ``collect`` attaches up to 10 further violations to the first refusal (Assistant
    writes); the default reports the first rule only. ``serialized`` is the canonical
    serialization the caller already holds, so a write serializes once; a read of a
    stored body passes ``size_guard=False`` and serializes nothing."""
    checks = Checks(collect)
    profile, main = _check_root(root)
    head = _children(root)[0]
    fragments = {}
    for node in root.iter(*SVG_ID_TAGS):
        if node.get('id') is not None:
            fragments.setdefault(node.get('id'), SVG_ID_TAGS[node.tag])
    style = next((node for node in _children(head) if node.tag == 'style'), None)
    checks.run(check_stylesheet, style.text or '' if style is not None else '', profile=profile,
               fragments=fragments, checks=checks)
    nodes = []
    for node in root.iter():
        if isinstance(node.tag, str):
            nodes.append(node)
        elif not isinstance(node, etree._Comment):
            checks.run(_fail, 'html_input')
    context = Context(profile, main, fragments)
    context.index(root)
    failed = set()
    for phase in (check_element, check_placement, check_ids):
        for node in nodes:
            if node not in failed and not checks.run(phase, node, context):
                failed.add(node)
    for node in nodes:
        if node.tag == 'figure' and 'data-chart' in node.attrib and node not in failed:
            checks.run(check_chart, node)
        if node.tag == 'table' and node not in failed:
            checks.run(check_table, node)
    checks.finish()
    if not size_guard:
        return None
    # The size guard measures canonical UTF-8 bytes, not the input (H14).
    canonical = serialized if serialized is not None else _serialize(deepcopy(root))
    if len(canonical) > MAX_BYTES:
        _fail('file_size')
    return canonical


def _parse(source: str | bytes, *, collect: bool = False, size_guard: bool = True,
           serialized: bytes | None = None, repairs: list[dict] | None = None) -> tuple[html.HtmlElement, bytes | None]:
    raw = source_bytes(source)
    try:
        root = html.document_fromstring(raw, parser=_parser())
    except (etree.ParserError, etree.XMLSyntaxError, ValueError):
        # A forbidden tag that breaks the parser still reports its own rule.
        guard_source(raw.decode('utf-8'))
        _fail('html_input')
    with _deck_rules():
        _normalize_tree_controls(root)
    generated_ids = set()
    if repairs is not None:
        counts, generated_ids = repair_tree(root)
        repairs.extend(counts)
    try:
        canonical = validate_output(root, collect=collect, size_guard=size_guard, serialized=serialized)
        guard_source(raw.decode('utf-8'))
    except OutputHTMLValidationError as error:
        # A refusal must locate faults using only ids present in the authored body.
        if error.element_id in generated_ids:
            error.element_id = None
        for violation in error.violations:
            if violation['element_id'] in generated_ids:
                violation['element_id'] = None
        raise
    return root, canonical


def parse_output(source: str | bytes, *, collect: bool = False, size_guard: bool = True) -> html.HtmlElement:
    """Parse UTF-8 HTML and refuse any contract violation before returning a tree.
    ``size_guard=False`` skips the canonical serialization, for reads of stored bodies."""
    return _parse(source, collect=collect, size_guard=size_guard)[0]


def serialize_output(root: html.HtmlElement) -> bytes:
    return validate_output(root)


def canonicalize_output(source: str | bytes) -> bytes:
    """One parse and one serialization: the size guard's canonical bytes are the result."""
    return _parse(source)[1]


def canonicalize_output_tree(source: str | bytes, *, repairs: list[dict] | None = None) -> tuple[html.HtmlElement, bytes]:
    """Return canonical bytes and their validated tree; serialization uses a copy.

    Without a repair sink the tree matches parse_output(source, size_guard=False).
    An inline Assistant write supplies a sink and receives the repaired tree instead.
    """
    # Only inline Assistant writes supply the repair sink. Collect their remaining
    # faults on this same repaired tree, so a refusal never reparses the original body.
    root, canonical = _parse(source, collect=repairs is not None, repairs=repairs)
    assert canonical is not None  # the size guard always serializes
    return root, canonical
