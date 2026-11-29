"""Review decisions preserve authored locations, unsupported tags and CSS hooks."""

from lxml import html
import pytest

from app.content.formats.refusals import output_refusal_fields
from app.content.output_html_repair import repair_tree
from app.services.candidate_workspace_change_compiler_support import _canonical_content as canonical_content
from app.services.candidate_workspace_change_errors import CandidateWorkspaceChangeCompilerError
from html_format_helpers import template
from output_html_helpers import doc
from output_repair_helpers import compiler_workspace, compile_write

MODE = {'content_mode': 'output_html_v1'}


def refusal_fields(call):
    with pytest.raises(CandidateWorkspaceChangeCompilerError) as caught:
        call()
    return str(caught.value), output_refusal_fields(caught.value)


@pytest.mark.parametrize('source', [
    doc('<p onclick="x">Bad</p>'),
    doc('<code>x</code>'),
    doc('<pre><code>x</code></pre>'),
    doc('<ul><li data-id="outer">Outer<ul>Loose text<li data-id="inner">Inner</li></ul></li></ul>'),
    doc('<figure><svg aria-hidden="true"><code data-id="c">x</code></svg>'
        '<figcaption data-id="f">C</figcaption></figure>'),
    doc('<figure><svg aria-hidden="true"><p data-id="x"><code>y</code></p></svg>'
        '<figcaption data-id="f">C</figcaption></figure>'),
])
def test_review_m1_refusals_equal_the_strict_base_path(monkeypatch, source):
    expected = refusal_fields(lambda: canonical_content(source, MODE))
    with compiler_workspace(monkeypatch):
        assert refusal_fields(lambda: compile_write(source)) == expected


@pytest.mark.parametrize(('outer', 'inner'), [('ol', 'ul'), ('ul', 'ol'), ('ol', 'ol')])
def test_nested_lists_involving_ordered_lists_keep_the_strict_write_refusal(monkeypatch, outer, inner):
    source = doc(f'<{outer}><li data-id="a">A<{inner}><li data-id="b">B</li></{inner}></li>'
                 f'<li data-id="c">C</li></{outer}>')
    root = html.document_fromstring(source)
    counts, _ = repair_tree(root)
    assert counts == []
    assert [item.get('data-id') for item in root.findall(f'body/main/{outer}/li/{inner}/li')] == ['b']
    expected = refusal_fields(lambda: canonical_content(source, MODE))
    assert expected[1]['rule'] == 'content_model'
    with compiler_workspace(monkeypatch):
        assert refusal_fields(lambda: compile_write(source)) == expected


@pytest.mark.parametrize(('attribute', 'counts'), [
    ('class="nested"', []),
    ('data-id="stray"', [{'rule': 'structural_id', 'count': 1}]),
])
def test_nested_unordered_lists_with_attributes_stay_nested(monkeypatch, attribute, counts):
    source = doc(f'<ul><li data-id="a">A<ul {attribute}><li data-id="b">B</li></ul></li></ul>')
    root = html.document_fromstring(source)
    assert repair_tree(root)[0] == counts
    assert root.find('body/main/ul/li/ul/li').get('data-id') == 'b'
    with compiler_workspace(monkeypatch):
        _, refusal = refusal_fields(lambda: compile_write(source))
    assert refusal['rule'] == 'content_model'


def test_generated_locations_are_null_in_first_and_further_faults(monkeypatch):
    body = '<p onclick="x">One</p><p onclick="y">Two</p><p data-id="repair-1" onclick="z">Three</p>'
    with compiler_workspace(monkeypatch):
        _, first = refusal_fields(lambda: compile_write(doc(body)))
    assert first['element_id'] is None
    assert [item['element_id'] for item in first['violations']] == [None, 'repair-1']


def test_repair_reports_exactly_the_generated_ids():
    root = html.document_fromstring(doc('<p data-id="repair-1">Kept</p><p>New</p>'))
    counts, generated = repair_tree(root)
    assert counts == [{'rule': 'missing_id', 'count': 1}]
    assert generated == {'repair-2'}


@pytest.mark.parametrize('parent', ['div', 'section', 'pre'])
def test_code_under_a_non_text_ancestor_keeps_tag_and_id(parent):
    root = html.document_fromstring(doc(f'<{parent}><code data-id="keep">Value</code></{parent}>'))
    counts, generated = repair_tree(root)
    assert root.find('.//code').get('data-id') == 'keep'
    assert counts == [] and generated == set()


def test_code_below_inline_marks_and_nested_code_still_converts(monkeypatch):
    with compiler_workspace(monkeypatch):
        compiled = compile_write(doc('<p data-id="p"><strong><code>A<code>B</code></code></strong></p>'))
    assert '<code' not in compiled.operations[0]['operation_payload']['content']
    assert list(compiled.repairs) == [{'rule': 'forbidden_element', 'count': 2}]


@pytest.mark.parametrize('stylesheet', [
    'div[data-id="kpis"]{display:grid;grid-template-columns:1fr 1fr}',
    '/* data-id */ div.cards{display:grid}',
    *[f'div[{name}="kpis"]{{display:grid;grid-template-columns:1fr 1fr}}' for name in (
        'DATA-ID', 'Data-Id', r'data\-id', r'data\2d id', r'data-\69 d', r'\64 ata-id',
    )],
])
def test_a_stylesheet_naming_data_id_keeps_all_stray_ids(monkeypatch, stylesheet):
    source = doc('<div data-id="kpis"><p data-id="a">A</p><p data-id="b">B</p></div>', stylesheet)
    expected = refusal_fields(lambda: canonical_content(source, MODE))
    with compiler_workspace(monkeypatch):
        actual = refusal_fields(lambda: compile_write(source))
    assert actual == expected
    assert actual[1]['rule'] == 'structural_id'


def test_the_same_layout_with_a_class_selector_is_repaired(monkeypatch):
    source = doc('<div class="cards" data-id="kpis"><p data-id="a">A</p><p data-id="b">B</p></div>',
                 'div.cards{display:grid;grid-template-columns:1fr 1fr}')
    with compiler_workspace(monkeypatch):
        compiled = compile_write(source)
    assert 'data-id="kpis"' not in compiled.operations[0]['operation_payload']['content']
    assert list(compiled.repairs) == [{'rule': 'structural_id', 'count': 1}]


def test_stylesheet_guard_keeps_code_id_but_allows_other_repairs():
    root = html.document_fromstring(doc('<div data-id="keep"><p><code data-id="code-id">A</code>'
        '<code>B</code></p></div>', '[data-id="keep"]{padding:1px}'))
    counts, generated = repair_tree(root)
    assert root.find('.//div').get('data-id') == 'keep'
    assert root.find('.//code').get('data-id') == 'code-id'
    assert root.find('.//span').text == 'B'
    assert counts == [{'rule': 'forbidden_element', 'count': 1}, {'rule': 'missing_id', 'count': 1}]
    assert generated == {'repair-1'}


def test_stylesheet_guard_keeps_the_authored_code_refusal(monkeypatch):
    body = doc('<p data-id="p"><code data-id="keep">Value</code></p>', '/* data-id */')
    expected = refusal_fields(lambda: canonical_content(body, MODE))
    with compiler_workspace(monkeypatch):
        actual = refusal_fields(lambda: compile_write(body))
    assert actual == expected
    assert actual[1]['rule_detail'] == 'code'


@pytest.mark.parametrize('profile', ['document', 'email', 'deck'])
def test_clean_noncanonical_templates_keep_the_strict_base_bytes(monkeypatch, profile):
    body = template(profile)
    expected = canonical_content(body, MODE)
    assert body != expected
    with compiler_workspace(monkeypatch):
        compiled = compile_write(body)
    assert compiled.operations[0]['operation_payload']['content'] == expected
    assert compiled.repairs == ()


@pytest.mark.parametrize('profile', ['document', 'email', 'deck'])
@pytest.mark.parametrize('fault', ['attribute', 'css'])
def test_invalid_templates_without_repairable_faults_keep_all_base_fields(monkeypatch, profile, fault):
    body = template(profile)
    if fault == 'attribute':
        body = body.replace(' data-id=', ' onclick="x" data-id=', 1)
    elif '</style>' in body:
        body = body.replace('</style>', 'p{order:1}</style>')
    else:
        body = body.replace('</head>', '<style>p{order:1}</style></head>')
    expected = refusal_fields(lambda: canonical_content(body, MODE))
    with compiler_workspace(monkeypatch):
        assert refusal_fields(lambda: compile_write(body)) == expected
