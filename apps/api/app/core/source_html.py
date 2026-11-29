"""Static pack-build checks, text projection and quote checks for source_html_v1.

Contract: architecture/source-html-v1.md. One WHATWG-conformant parse
(justhtml, scripting enabled as in the source frame) is the only view of a
source, for the checks and the projection alike. The checks therefore see the
elements, namespaces, decoded stylesheet text and script text a browser builds.
The server never runs source scripts. The headless-browser checks
(`source_network`, `source_script_error`) belong to the pack build tool, which
writes `source_checked_sha256` after they pass; `check_source_stamp` is the
API side of that hand-off.
"""
from __future__ import annotations

import hashlib

import json

import math

import re

import unicodedata

from collections.abc import Callable, Iterator, Mapping

from typing import Any

from justhtml import Element, JustHTML, Node

from app.content.candidate_workspace_identity import workspace_content_hash
from app.content.source_html_rules import (
    BLOCK_TAGS,
    DATA_BLOCK_ATTRIBUTE,
    DATA_BLOCK_TYPE,
    FORBIDDEN_TAGS,
    HTML_COLOUR_ATTRIBUTES,
    IMAGE_DATA_URL,
    LOADING_ATTRIBUTES,
    MATHML_COLOUR_ATTRIBUTES,
    MAX_BYTES,
    SHADOW_ROOT_ATTRIBUTES,
    SOURCE_EMAIL_FIELDS,
    STAMP_KEY,
    SVG_ANIMATION_ELEMENTS,
    SVG_ANIMATION_TAGS,
    SVG_ANIMATION_VALUES,
    SVG_BLOCK_TAGS,
    SVG_CSS_ATTRIBUTES,
    SVG_PAINT_ATTRIBUTES,
    TEXT_EXCLUDED_TAGS,
    WEBRTC_NAMES,
    SourceHTMLValidationError,
    _fail,
)
from app.core.source_html_css import SourceCss, check_same_document_urls, colour_target
from app.core.source_html_email import check_source_email
from app.core.source_html_document import check_source_document

# The renderer's strict prefix (apps/app/components/candidate/cowork/
# source-frame-document.ts): only HTML ASCII whitespace separates, and a quote
# only delimits an attribute value. `head` takes no attributes (contract), and
# meta carries exactly charset="utf-8". Shared corpus:
# apps/api/fixtures/source_html_v1/head_prefix_cases.json.
_WS = '[\t\n\f\r ]'
_VALUE = '(?:"[^"]*"|\'[^\']*\'|[^\t\n\f\r "\'=<>`]+)'
_ATTRIBUTES = rf'(?:{_WS}+[A-Za-z][A-Za-z0-9_:.-]*(?:{_WS}*={_WS}*{_VALUE})?)*'
_HEAD_PREFIX = re.compile(
    rf'{_WS}*<!doctype{_WS}+html{_WS}*>{_WS}*<html{_ATTRIBUTES}{_WS}*>{_WS}*<head{_WS}*>'
    rf'{_WS}*<meta{_WS}+charset{_WS}*={_WS}*({_VALUE}){_WS}*/?>', re.I | re.A)
_WHITESPACE = re.compile(r'\s+')
_URL_ATTRIBUTES = frozenset({'href', 'xlink:href', 'src', 'action', 'formaction', 'data'})
_C0_AND_SPACE = ''.join(map(chr, range(0x21)))
_MARKDOWN_SPECIAL = re.compile(r'([\\`*_\[\]<>#|!&~])')  # inline syntax, HTML, entities, tables
_LINE_START = re.compile(r'([-+=])|(\d{1,9})([.)])')  # list items, thematic breaks


def validate_source_html(content: str) -> None:
    """Run the static checks; raise SourceHTMLValidationError on the first failure.

    Order: size, head prefix, title, then each element in document
    order with template contents (forbidden element, external resource,
    colour literal, WebRTC name), then colours read through var(), then data blocks.
    """
    document = _parse(content, check=True)
    head, _ = _head_and_body(document)
    titles = [child for child in head.children if _is(child, 'title')]
    if len(titles) != 1 or not _collapse(_text(titles[0])):
        _fail('source_document', 'title')
    check_source_document(document, scripted=_has_script(document))
    css = SourceCss()
    for node in _elements(document, templates=True):
        _check_element(node, css)
    css.finish()
    blocks = _data_blocks(document)
    for block in blocks:
        _load_data(block)
    if not blocks and _has_script(document):
        _fail('source_data_block_missing')
    check_source_email(document)


def static_source_stamp(content: str) -> str | None:
    """The stamp of a source without a script that passes the static checks, else None.

    The headless check catches script behaviour (requests, navigation, errors). A source without a
    script element, an `on*` attribute or a `javascript:` URL has none, so the static checks are its
    whole pack build check. A data block is a script element too, and an SVG animation element
    needs the headless check like a script."""
    validate_source_html(content)
    return None if _needs_browser(_parse(content, check=False)) else workspace_content_hash(content)


def check_source_stamp(content: str, metadata: Mapping[str, Any] | None) -> None:
    """API pack validation, after the static checks: a source with a script needs the pack build
    stamp of its content; a source without one is checked by the static checks alone."""
    stamp = (metadata or {}).get(STAMP_KEY)
    if stamp == workspace_content_hash(content) or not _needs_browser(_parse(content, check=False)):
        return
    _fail('source_unchecked')


def check_authored_source_profile(content: str) -> None:
    """New bundles require a profile unless the source has script behaviour."""
    document = _parse(content, check=False)
    check_source_document(document, scripted=_has_script(document))
    root = next(child for child in document.children if _is(child, 'html'))
    profile = root.attrs.get('data-profile')
    if profile not in ('document', 'email'):
        if 'data-profile' in root.attrs:
            _fail('profile_unknown')
        if not _has_script(document):
            _fail('source_profile_required')


def extract_source_text(content: str) -> dict[str, Any]:
    """Return source_text_v1 ({title, text, data}) from the static DOM."""
    document = _parse(content, check=False)
    head, body = _head_and_body(document)
    title = next((child for child in head.children if _is(child, 'title')), None)
    root = next(child for child in document.children or [] if _is(child, 'html'))
    labels = {name: f'{name.capitalize()}: ' for name in SOURCE_EMAIL_FIELDS}
    email_fields = {
        id(field): labels[field.attrs['data-field']]
        for header in _elements(body, templates=False) if _is(header, 'header') and 'data-email' in header.attrs
        for field in header.children if _is(field, 'p') and field.attrs.get('data-field') in labels
    } if root.attrs.get('data-profile') == 'email' else {}
    blocks: list[str] = []
    pending: list[str] = []

    def flush() -> None:
        text = _collapse(''.join(pending))
        pending.clear()
        if text:
            blocks.append(text)

    stack: list[tuple[Node, bool]] = [(body, False)]
    while stack:
        node, leaving = stack.pop()
        if leaving:
            flush()
        elif node.name == '#text':
            pending.append(node.data)
        elif isinstance(node, Element) and node.name not in TEXT_EXCLUDED_TAGS:
            if _is(node, 'br'):
                pending.append(' ')
            if (node.namespace == 'html' and node.name in BLOCK_TAGS) or (
                    node.namespace == 'svg' and node.name in SVG_BLOCK_TAGS):
                flush()
                stack.append((node, True))
            if id(node) in email_fields:
                pending.append(email_fields[id(node)])
            stack.extend((child, False) for child in reversed(node.children))
    return {
        'title': _collapse(_text(title)) if title is not None else '',
        'text': '\n\n'.join(blocks),
        'data': [{'name': block.attrs[DATA_BLOCK_ATTRIBUTE] or '', 'value': _load_data(block)}
                 for block in _data_blocks(document)],
    }


def render_source_text(projection: Mapping[str, Any]) -> str:
    """The plain projection for `read`, grep, shell snapshots and scoring evidence.

    The structure of `render_source_markdown` without escaping, so a search
    for literal source text (`R&D`, `[draft]`, `x_y`, `<tag>`) matches.
    """
    return _render(projection, _collapse)


def render_source_markdown(projection: Mapping[str, Any]) -> str:
    """The projection for surfaces that render Markdown.

    Source text stays literal: every paragraph is escaped, so markup such as
    `<iframe>`, `**x**` or a backtick fence renders as the characters written.
    """
    return _render(projection, _markdown_line)


def _render(projection: Mapping[str, Any], line: Callable[[str], str]) -> str:
    """Title, text, then each data block as fenced JSON under its name.

    Data blocks use `indent=0`: one value per line and no depth indentation,
    so output grows linearly with the input and each figure sits on its own
    short line, where a line-based search shows it.
    """
    parts = [f"# {line(projection['title'])}"] if projection['title'] else []
    if projection['text']:
        parts.append('\n\n'.join(map(line, projection['text'].split('\n\n'))))
    for block in projection['data']:
        body = json.dumps(block['value'], ensure_ascii=False, indent=0)
        fence = '`' * max(3, 1 + max((len(run) for run in re.findall('`+', body)), default=0))
        parts.append(f"{f'## {line(block['name'])}'.rstrip()}\n\n{fence}json\n{body}\n{fence}")
    return '\n\n'.join(parts)


def _markdown_line(text: str) -> str:
    """One line of literal text: escape inline syntax, then a list or break marker at its start."""
    escaped = _MARKDOWN_SPECIAL.sub(r'\\\1', _collapse(text))
    marker = _LINE_START.match(escaped)
    if marker is None:
        return escaped
    start = f'\\{marker[1]}' if marker[1] else f'{marker[2]}\\{marker[3]}'
    return start + escaped[marker.end():]


def normalize_quote(text: str) -> str:
    """NFC, whitespace runs to one space, trim."""
    return _collapse(unicodedata.normalize('NFC', text))


def quote_sha256(quote: str) -> str:
    return hashlib.sha256(normalize_quote(quote).encode('utf-8')).hexdigest()


def quote_verified(quote: str, projection: Mapping[str, Any]) -> bool:
    """True when the quote occurs in the projection text or a data-block string value."""
    needle = normalize_quote(quote)
    if not needle:
        raise ValueError('quote is empty after normalization')
    if needle in normalize_quote(projection['text']):
        return True
    return any(needle in normalize_quote(value)
               for block in projection['data'] for value in _string_values(block['value']))


def _collapse(text: str) -> str:
    return _WHITESPACE.sub(' ', text).strip()


def _string_values(value: Any) -> Iterator[str]:
    """String values (not keys), with an explicit stack: JSON nests deeper than Python recursion."""
    stack = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, str):
            yield current
        elif isinstance(current, list):
            stack.extend(current)
        elif isinstance(current, dict):
            stack.extend(current.values())


def _head_prefix_accepted(content: str) -> bool:
    match = _HEAD_PREFIX.match(content)
    if match is None:
        return False
    charset = match.group(1)
    return (charset[1:-1] if charset[0] in '"\'' else charset).lower() == 'utf-8'


def _parse(content: str, *, check: bool) -> Node:
    if not isinstance(content, str):
        _fail('source_document', 'body is not text')
    try:
        raw = content.encode('utf-8')
    except UnicodeEncodeError:
        _fail('source_document', 'utf-8')
    if check:
        if len(raw) > MAX_BYTES:
            _fail('source_file_size')
        if not _head_prefix_accepted(content):
            _fail('source_head_order')
    return JustHTML(content, sanitize=False, scripting_enabled=True, iframe_srcdoc=True).root


def _head_and_body(document: Node) -> tuple[Element, Element]:
    # The parser always builds html and head; a frameset document has no body.
    root = next(child for child in document.children if _is(child, 'html'))
    head = next(child for child in root.children if _is(child, 'head'))
    body = next((child for child in root.children if _is(child, 'body')), None)
    if body is None:
        _fail('source_forbidden_element', 'frameset')
    return head, body


def _is(node: Node, name: str) -> bool:
    return isinstance(node, Element) and node.namespace == 'html' and node.name == name


def _elements(node: Node, *, templates: bool) -> Iterator[Element]:
    """Elements in document order, iteratively; `templates` adds template contents."""
    stack = [node]
    while stack:
        current = stack.pop()
        children = list(current.children or [])
        contents = getattr(current, 'template_content', None) if templates else None
        if contents is not None:
            children = list(contents.children or []) + children
        if isinstance(current, Element):
            yield current
        stack.extend(reversed(children))


def _text(node: Node) -> str:
    """Descendant text, without template contents."""
    return ''.join(child.data for child in _descendants(node) if child.name == '#text')


def _descendants(node: Node) -> Iterator[Node]:
    stack = list(reversed(node.children or []))
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.children or []))


def _check_element(node: Element, css: SourceCss) -> None:
    tag = node.name
    attributes = {name.lower(): value or '' for name, value in (node.attrs or {}).items()}
    if tag in FORBIDDEN_TAGS or (tag == 'meta' and 'http-equiv' in attributes):
        _fail('source_forbidden_element', tag)
    if _is(node, 'template') and (shadow := SHADOW_ROOT_ATTRIBUTES & attributes.keys()):
        _fail('source_forbidden_element', f'template[{min(shadow)}]')
    if _is(node, 'img') and 'src' not in attributes:
        _fail('source_external_resource', 'img without src')
    for name, value in attributes.items():
        _check_attribute(tag, node.namespace, name, value, css)
    if node.namespace == 'svg' and tag in SVG_ANIMATION_TAGS:
        _check_animation_target(tag, attributes, css)
    if tag == 'style':
        css.stylesheet(_text(node), 'style' if node.namespace == 'html' else f'{node.namespace} style')
    if tag == 'script' and not _is_data_block(node) and WEBRTC_NAMES.search(_text(node)):
        _fail('source_webrtc', 'script')


def _check_attribute(tag: str, namespace: str, name: str, value: str, css: SourceCss) -> None:
    url = value.strip(' \t\n\f\r')
    if (name in LOADING_ATTRIBUTES
            or (name == 'src' and (tag == 'script' or not IMAGE_DATA_URL.match(url)))
            or (name == 'background' and not IMAGE_DATA_URL.match(url))
            or (name in ('href', 'xlink:href') and tag not in ('a', 'area')
                and not url.startswith('#') and not IMAGE_DATA_URL.match(url))
            or (tag in SVG_ANIMATION_TAGS and name == 'attributename'
                and url.lower() in ('href', 'xlink:href'))):
        _fail('source_external_resource', f'{tag}[{name}]')
    if tag in SVG_ANIMATION_TAGS and name in SVG_ANIMATION_VALUES:
        check_same_document_urls(value, f'{tag}[{name}]')
    if (name.startswith('on') or _javascript_url(name, value)) and WEBRTC_NAMES.search(value):
        _fail('source_webrtc', f'{tag}[{name}]')
    if name == 'style':
        css.declarations(value, f'{tag} style')
    if namespace == 'svg' and name in SVG_PAINT_ATTRIBUTES and not (name == 'fill' and tag in SVG_ANIMATION_TAGS):
        _fail('source_color_literal', f'{tag}[{name}]')
    if namespace == 'math' and name in MATHML_COLOUR_ATTRIBUTES:
        _fail('source_color_literal', f'{tag}[{name}]')
    if namespace == 'svg' and name in SVG_CSS_ATTRIBUTES:
        css.value(name, value, tag)
    if namespace == 'html' and (name == 'bgcolor' or name in HTML_COLOUR_ATTRIBUTES.get(tag, ())):
        _fail('source_color_literal', f'{tag}[{name}]')


def _check_animation_target(tag: str, attributes: Mapping[str, str], css: SourceCss) -> None:
    """An SVG animation sets its target as the attribute would, so the attribute rules apply (H10, H16).

    A colour-valued target is refused whatever the values, like a paint attribute: a token in an
    animation value is no better supported than one in a presentation attribute. Colour animations
    go in CSS (`@keyframes` with tokens). A CSS-valued target has each value checked as a declaration."""
    target = attributes.get('attributename', '').strip(' \t\n\f\r').lower()
    if target in SVG_PAINT_ATTRIBUTES or colour_target(target):
        _fail('source_color_literal', f'{tag}[attributeName={target}]')
    if target in SVG_CSS_ATTRIBUTES:
        for name in sorted(SVG_ANIMATION_VALUES & attributes.keys()):
            for item in attributes[name].split(';') if name == 'values' else (attributes[name],):
                css.value(target, item, f'{tag}[{name}]')


def _is_data_block(node: Element) -> bool:
    # Any namespace, as the contract's selector matches in a browser.
    attributes = node.attrs or {}
    return (node.name == 'script' and attributes.get(DATA_BLOCK_ATTRIBUTE) is not None
            and (attributes.get('type') or '').lower() == DATA_BLOCK_TYPE)


def _data_blocks(document: Node) -> list[Element]:
    return [node for node in _elements(document, templates=False) if _is_data_block(node)]


def _javascript_url(name: str, value: str) -> bool:
    # URL parsing removes tabs and newlines and strips leading C0 controls and spaces.
    return name in _URL_ATTRIBUTES and re.sub(
        '[\t\n\r]', '', value).lstrip(_C0_AND_SPACE).lower().startswith('javascript:')


def _has_script(document: Node) -> bool:
    """A script element of any type, an event handler attribute or a javascript: URL."""
    for node in _elements(document, templates=True):
        if node.name == 'script' or any(
                name.lower().startswith('on') or _javascript_url(name.lower(), value or '')
                for name, value in (node.attrs or {}).items()):
            return True
    return False


def _needs_browser(document: Node) -> bool:
    """A script, or an SVG animation element: behaviour that only the headless check observes."""
    return _has_script(document) or any(node.namespace == 'svg' and node.name in SVG_ANIMATION_ELEMENTS
                                        for node in _elements(document, templates=True))


def _load_data(block: Element) -> Any:
    """Strict JSON: no NaN or Infinity, no overflowing numbers, no repeated keys,
    and no lone surrogate escapes, so every projection encodes as UTF-8."""
    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        if len({key for key, _ in items}) != len(items):
            raise ValueError('repeated key')
        return dict(items)

    def finite(token: str) -> float:
        number = float(token)
        if not math.isfinite(number):
            raise ValueError('number out of range')
        return number

    def constant(token: str) -> None:
        raise ValueError(token)

    try:
        value = json.loads(_text(block), object_pairs_hook=pairs, parse_float=finite, parse_constant=constant)
        json.dumps(value, ensure_ascii=False).encode('utf-8')
        return value
    except (ValueError, RecursionError):
        raise SourceHTMLValidationError('source_data_block_json', block.attrs.get(DATA_BLOCK_ATTRIBUTE)) from None
