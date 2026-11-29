"""Static grammar of the opt-in document source profile."""

from justhtml import Element, Node

from app.content.source_html_rules import _fail

_TAGS = frozenset('html head meta title body main h1 h2 h3 h4 p ul ol li table thead tbody tr th td blockquote hr strong em a br'.split())
_ATTRS = {'html': {'data-profile'}, 'meta': {'charset'}, 'p': {'data-meta'}, 'a': {'href'},
          'ol': {'start'}, 'th': {'scope', 'colspan', 'rowspan'}, 'td': {'colspan', 'rowspan'}}


def check_source_document(document: Node, *, scripted: bool) -> None:
    root = next(child for child in document.children if isinstance(child, Element) and child.name == 'html')
    if root.attrs.get('data-profile') != 'document':
        return
    if scripted:
        _fail('source_document_profile:script')
    meta = []
    for node in [root, *root.query('*')]:
        if node.name == 'style':
            _fail('source_document_profile:style_element')
        if 'style' in node.attrs:
            _fail('source_document_profile:style_attribute')
        if 'class' in node.attrs:
            _fail('source_document_profile:class_attribute')
        if node.namespace != 'html' or node.name not in _TAGS:
            _fail('source_document_profile:element')
        if 'data-meta' in node.attrs:
            meta.append(node)
            siblings = [child for child in node.parent.children if isinstance(child, Element)
                        or (child.name == '#text' and child.data.strip())]
            index = siblings.index(node)
            if node.name != 'p' or not index or siblings[index - 1].name != 'h1' or len(meta) > 1:
                _fail('source_document_profile:meta')
        if node.attrs.keys() - {'lang', 'dir', 'title'} - _ATTRS.get(node.name, set()):
            _fail('source_document_profile:attribute')
