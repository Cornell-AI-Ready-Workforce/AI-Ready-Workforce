"""Static checks for the opt-in source email header (L589)."""

import re

from justhtml import Element, Node

from app.content.source_html_rules import SOURCE_EMAIL_FIELDS, TEXT_EXCLUDED_TAGS, _fail

_LABEL = re.compile(r'^(?:' + '|'.join(SOURCE_EMAIL_FIELDS) + r')\s*:', re.I)
_ZERO_WIDTH = re.compile('[\u200b-\u200d\ufeff]')


def check_source_email(document: Node) -> None:
    root = next(child for child in document.children or [] if isinstance(child, Element) and child.name == 'html')
    if root.attrs.get('data-profile') != 'email':
        return
    headers = root.query('header[data-email]')
    bodies = root.query('section[data-body]')
    if len(headers) != 1 or len(bodies) != 1 or root.query('header[data-email] + section[data-body]') != bodies:
        _fail('source_email_structure')
    if (root.query('[data-email]') != headers or root.query('[data-body]') != bodies
            or any(not isinstance(node, Element) or node.namespace != 'html' for node in [*headers, *bodies])):
        _fail('source_email_structure')
    header = headers[0]
    names: list[str] = []
    required = {'from', 'to', 'subject'}
    fields = [child for child in header.children or [] if isinstance(child, Element)]
    if root.query('[data-field]') != fields:
        _fail('source_email_structure')
    for child in header.children or []:
        if child.name == '#text' and child.text.strip():
            _fail('source_email_structure')
        if not isinstance(child, Element):
            continue
        if child.namespace != 'html' or child.name != 'p':
            _fail('source_email_structure')
        name = child.attrs.get('data-field')
        if name not in SOURCE_EMAIL_FIELDS:
            _fail('source_email_field_unknown', 'data-field')
        if name in names:
            _fail('source_email_field_repeated', name)
        names.append(name)
        if any(isinstance(node, Element) and node.name in TEXT_EXCLUDED_TAGS for node in child.query('*')):
            _fail('source_email_structure')
        value = _ZERO_WIDTH.sub('', child.to_text(separator='', strip=False)).strip()
        if name in required and not value:
            _fail('source_email_field_missing', name)
        if name != 'subject' and _LABEL.match(value):
            _fail('source_email_field_label', name)
    for name in SOURCE_EMAIL_FIELDS:
        if name in required and name not in names:
            _fail('source_email_field_missing', name)
    if names != [name for name in SOURCE_EMAIL_FIELDS if name in names]:
        _fail('source_email_field_order')
