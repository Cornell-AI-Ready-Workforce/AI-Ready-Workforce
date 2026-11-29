"""Document source grammar and its unchanged text projections."""

import pytest

from app.content.formats import format_spec
from app.content.source_html_rules import SourceHTMLValidationError
from app.core.source_html import validate_source_html


DOCUMENT = ('<!DOCTYPE html><html lang="en" data-profile="document"><head><meta charset="utf-8">'
            '<title>Policy</title></head><body><main><h1>Policy</h1><p data-meta>Version 2</p>'
            '<h2>Rules</h2><p>Read <strong>this</strong> <a href="https://example.test">link</a>.</p>'
            '<ol start="2"><li>First<ul><li>Nested</li></ul></li></ol><blockquote><p>Quote</p></blockquote>'
            '<table><thead><tr><th scope="col">Name</th></tr></thead><tbody><tr><td>A</td></tr></tbody></table>'
            '<hr></main></body></html>')


def test_document_source_accepts_the_grammar_and_meta_stays_an_ordinary_paragraph():
    validate_source_html(DOCUMENT)
    spec = format_spec('source_html_v1')
    assert spec.profile(DOCUMENT, {}) == 'document'
    for name in ('read_text', 'scoring_text', 'submission_markdown'):
        assert getattr(spec, name)(DOCUMENT) == getattr(spec, name)(DOCUMENT.replace(' data-meta', ''))


@pytest.mark.parametrize(('old', 'new', 'rule'), [
    ('</head>', '<style>p{color:var(--doc-fg)}</style></head>', 'style_element'),
    ('<p data-meta>', '<p data-meta style="font-size:14px">', 'style_attribute'),
    ('<h1>', '<h1 class="title">', 'class_attribute'),
    ('</head>', '<script>alert(1)</script></head>', 'script'),
    ('<h1>', '<h1 onclick="alert(1)">', 'script'),
    ('https://example.test', 'javascript:alert(1)', 'script'),
    ('<hr>', '<div>Layout</div>', 'element'),
    ('<hr>', '<svg></svg>', 'element'),
    ('<hr>', '<template><p>Hidden</p></template>', 'element'),
    ('<hr>', '<p width="500">Width</p>', 'attribute'),
    ('<p data-meta>Version 2</p>', '<p>Gap</p><p data-meta>Version 2</p>', 'meta'),
    ('<p data-meta>', 'Gap<p data-meta>', 'meta'),
    ('<h2>Rules</h2>', '<h2>Rules</h2><p data-meta>Other</p>', 'meta'),
    ('<h1>', '<h1 data-meta>', 'meta'),
])
def test_document_source_refuses_layout_scripts_and_bad_meta(old, new, rule):
    with pytest.raises(SourceHTMLValidationError) as refused:
        validate_source_html(DOCUMENT.replace(old, new, 1))
    assert refused.value.rule == f'source_document_profile:{rule}'


def test_legacy_unprofiled_styles_and_class_attributes_still_validate():
    body = DOCUMENT.replace(' data-profile="document"', '').replace('<h1>', '<h1 class="title">')
    validate_source_html(body.replace('</head>', '<style>h1{font-size:24px}</style></head>'))
