"""Mechanical repairs for inline Assistant output HTML writes."""

from copy import deepcopy
import re

from lxml import etree, html
import pytest

from app.content.output_html_rules import ID_PATTERN, OutputHTMLValidationError
from app.core.output_html import canonicalize_output, canonicalize_output_tree, guard_source, parse_output, validate_output
from app.core.output_html_text import extract_output_text, render_output_markdown
from output_html_helpers import doc


def repair(source):
    from app.content.output_html_repair import repair_tree

    root = html.document_fromstring(source)
    return root, repair_tree(root)[0]


@pytest.mark.parametrize(('items', 'expected', 'count'), [
    ('<li data-id="a">A<ul><li data-id="b">B</li></ul></li><li data-id="c">C</li>',
     [('a', 'A'), ('b', 'B'), ('c', 'C')], 1),
    ('<li data-id="a">A<ul><li data-id="b">B<ul><li data-id="c">C</li></ul></li>'
     '<li data-id="d">D</li></ul></li>', [('a', 'A'), ('b', 'B'), ('c', 'C'), ('d', 'D')], 2),
    ('<li data-id="a">A <em>before</em><ul><li data-id="b">B</li></ul> after <strong>end</strong></li>',
     [('a', 'A before after end'), ('b', 'B')], 1),
    ('<li data-id="a">A<ul><li data-id="b">B</li></ul> middle '
     '<ul><li data-id="c">C</li></ul>end</li>', [('a', 'A middle end'), ('b', 'B'), ('c', 'C')], 2),
], ids=['one-level', 'two-levels', 'tail-text', 'two-inner-lists'])
def test_nested_lists_lift_in_order_with_text_and_ids(items, expected, count):
    root, counts = repair(doc(f'<ul>{items}</ul>'))
    outer = root.find('body/main/ul')
    assert [item.tag for item in outer] == ['li'] * len(expected)
    assert [(item.get('data-id'), item.text_content()) for item in outer] == expected
    assert counts == [{'rule': 'content_model', 'count': count}]
    validate_output(root)


def test_nested_lists_lift_unordered_levels_and_leave_the_ordered_level():
    source = doc('<ul><li data-id="a">A<ul><li data-id="b">B<ol><li data-id="c">C'
                 '<ul><li data-id="d">D<ul><li data-id="e">E</li></ul></li></ul></li></ol></li>'
                 '</ul></li></ul>')
    root, counts = repair(source)
    outer = root.find('body/main/ul')
    assert [item.get('data-id') for item in outer] == ['a', 'b']
    assert [item.get('data-id') for item in outer[1].findall('ol/li')] == ['c']
    assert [item.get('data-id') for item in outer[1].findall('ol/li/ul/li')] == ['d', 'e']
    assert counts == [{'rule': 'content_model', 'count': 2}]
    with pytest.raises(OutputHTMLValidationError) as caught:
        validate_output(root)
    assert caught.value.rule == 'content_model'


@pytest.mark.parametrize(('left_space', 'tail', 'joined'), [
    ('', 'Beta', ' Beta'),
    (' ', 'Beta', ' Beta'),
    ('', ' Beta', ' Beta'),
    ('', '  ', '  '),
], ids=['no-space', 'left-space', 'right-space', 'whitespace-tail'])
@pytest.mark.parametrize('left', ['Alpha', '<strong>A</strong>lpha', '<strong>Alpha</strong>'],
                         ids=['item-text', 'inline-tail', 'inline-end'])
def test_nested_list_tail_joins_without_changing_existing_whitespace(left, left_space, tail, joined):
    inner_item = '<li data-id="b">B</li>'
    source = doc(f'<ul><li data-id="a">{left}{left_space}<ul>{inner_item}</ul>{tail}</li></ul>')
    expected = doc(f'<ul><li data-id="a">{left}{joined}</li>{inner_item}</ul>')
    repairs = []
    _, canonical = canonicalize_output_tree(source, repairs=repairs)
    assert canonical == canonicalize_output(expected)
    assert repairs == [{'rule': 'content_model', 'count': 1}]


def test_nested_list_lifts_in_deck_slide():
    from html_format_helpers import template

    source = template('deck').replace(
        '<li data-id="s2-b1"></li>', '<li data-id="s2-b1">A<ul><li data-id="s2-b2">B</li></ul></li>')
    repairs = []
    root, _ = canonicalize_output_tree(source, repairs=repairs)
    items = root.findall('body/main/section[@data-id="s2"]/ul/li')
    assert [(item.get('data-id'), item.text, len(item)) for item in items] == [
        ('s2-b1', 'A', 0), ('s2-b2', 'B', 0),
    ]
    assert repairs == [{'rule': 'content_model', 'count': 1}]


@pytest.mark.parametrize('inline', [
    '<code class="value">a<strong>b</strong>c</code>tail',
    '<code>outer<code>inner</code>end</code>',
    '<code data-id="stray">value</code>',
])
@pytest.mark.parametrize('tag', ['p', 'li'])
def test_code_keeps_children_text_tail_and_attributes(inline, tag):
    body = f'<{tag} data-id="text">Before {inline}</{tag}>'
    source = doc(f'<ul>{body}</ul>' if tag == 'li' else body)
    expected = html.document_fromstring(source.replace('<code', '<span').replace('</code>', '</span>'))
    for node in expected.iter('span'):
        node.attrib.pop('data-id', None)
    root, counts = repair(source)
    assert etree.tostring(root) == etree.tostring(expected)
    assert counts[0] == {'rule': 'forbidden_element', 'count': inline.count('<code')}
    assert counts[1:] == ([{'rule': 'structural_id', 'count': 1}] if 'data-id' in inline else [])


@pytest.mark.parametrize('tag', ['div', 'section', 'ul', 'ol', 'table', 'thead', 'tbody', 'figure', 'span'])
def test_stray_ids_are_removed_from_html_containers_and_marks(tag):
    root, counts = repair(doc(f'<{tag} data-id="stray"></{tag}>'))
    assert root.find(f'.//{tag}').get('data-id') is None
    assert counts == [{'rule': 'structural_id', 'count': 1}]


def test_slides_and_rows_keep_ids_and_svg_ids_stay_unchanged():
    source = doc('<section data-slide="1" data-id="slide"><table><tr data-id="row">'
                 '<td data-id="cell">x</td></tr></table><figure><svg aria-hidden="true" data-id="svg-stray">'
                 '<defs><linearGradient id="paint"></linearGradient></defs></svg>'
                 '<figcaption data-id="caption">C</figcaption></figure></section>').replace(
                     'data-profile="document"', 'data-profile="deck"').replace('main data-doc', 'main data-deck')
    root, counts = repair(source)
    assert counts == []
    assert root.find('.//section').get('data-id') == 'slide'
    assert root.find('.//tr').get('data-id') == 'row'
    assert root.find('.//svg').get('data-id') == 'svg-stray'
    assert root.find('.//lineargradient').get('id') == 'paint'


@pytest.mark.parametrize('profile', ['document', 'email', 'deck'])
def test_missing_ids_are_deterministic_valid_unique_and_reserve_present_ids(profile):
    from html_format_helpers import template

    root = html.document_fromstring(template(profile))
    for node in root.iter():
        node.attrib.pop('data-id', None)
    parent = root.find('.//section') if profile == 'deck' else (
        root.find('.//section[@data-body]') if profile == 'email' else root.find('.//main'))
    parent.append(html.fragment_fromstring('<p data-id="repair-1">Reserved</p>'))
    source = etree.tostring(root, method='html').decode()
    first, counts = repair(source)
    second, second_counts = repair(source)
    assert etree.tostring(first) == etree.tostring(second)
    assert counts == second_counts
    ids = [node.get('data-id') for node in first.iter() if node.get('data-id') is not None]
    assert len(ids) == len(set(ids))
    assert all(ID_PATTERN.fullmatch(value) for value in ids)
    assert ids.count('repair-1') == 1
    assert counts == [{'rule': 'missing_id', 'count': len(ids) - 1}]


@pytest.mark.parametrize('body', [
    '<p data-id="Bad">x</p>', '<p data-id="">x</p>', '<p data-id="same">x</p><p data-id="same">y</p>',
])
def test_present_invalid_and_duplicate_ids_are_not_repaired(body):
    source = doc(body)
    root, counts = repair(source)
    assert counts == []
    assert etree.tostring(root) == etree.tostring(html.document_fromstring(source))


@pytest.mark.parametrize('body', [
    '<p>A <code class="value">value</code> tail</p>',
    '<p data-id="p"><code data-id="stray">A<strong>B</strong>C</code>tail</p>',
    '<ul data-id="stray"><li><code>outer<code>inner</code></code></li></ul>',
    '<table data-id="table"><tr><td>Cell</td></tr></table>',
    '<div data-id="d"><section data-id="s"><p data-id="p"><span data-id="mark">x</span></p></section></div>',
    '<ol data-id="list"><li>Item</li></ol>',
    '<table><thead data-id="head"><tr><th>Header</th></tr></thead>'
    '<tbody data-id="body"><tr><td>Value</td></tr></tbody></table>',
    '<figure data-id="figure"><svg aria-hidden="true"><path d="M0 0"></path></svg><figcaption>Caption</figcaption></figure>',
])
def test_repair_preserves_markdown_and_is_idempotent(body):
    from app.content.output_html_repair import repair_tree

    source = doc(body)
    root, counts = repair(source)
    manual = html.document_fromstring(source.replace('<code', '<span').replace('</code>', '</span>'))
    expected_text = render_output_markdown(extract_output_text(manual))
    canonical = validate_output(root)
    assert render_output_markdown(extract_output_text(parse_output(canonical))) == expected_text
    before = deepcopy(root)
    assert counts
    assert repair_tree(root) == ([], set())
    assert etree.tostring(root) == etree.tostring(before)


@pytest.mark.parametrize('profile', ['document', 'email', 'deck'])
def test_generating_ids_in_each_profile_preserves_markdown(profile):
    from html_format_helpers import template

    original = template(profile)
    expected = render_output_markdown(extract_output_text(parse_output(canonicalize_output(original))))
    root, counts = repair(re.sub(r' data-id="[^"]*"', '', original))
    assert counts
    assert render_output_markdown(extract_output_text(parse_output(validate_output(root)))) == expected


def test_rich_source_guard_does_not_refuse_the_three_repairable_faults():
    guard_source(doc('<section data-id="stray"><p><code>value</code></p></section>'))


def test_clean_body_bytes_do_not_change():
    source = doc('<p data-id="p">Value</p>')
    root, counts = repair(source)
    assert counts == []
    assert validate_output(root) == canonicalize_output(source)
