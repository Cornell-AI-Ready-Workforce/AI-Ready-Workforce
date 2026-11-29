from __future__ import annotations

import json
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
import re

import pytest
from lxml import html

from app.core import deck_html
from app.content.deck_html_rules import REFUSAL_MESSAGES
from app.content.deck_html_rules import (
    DeckHTMLValidationError,
)
from app.core.deck_html_operations import (
    apply_ops,
)
from app.core.deck_html import (
    canonicalize_deck,
    extract_deck_text,
    flatten_text,
    parse_deck,
    serialize_deck,
    validate_deck,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "apps/api/fixtures/deck_v1"
FRONTEND_FIXTURES = ROOT / "apps/app/__tests__/fixtures/deck_v1"
STYLE = (FIXTURES / 'template.html').read_text().split('<style>', 1)[1].split('</style>', 1)[0]
CONTENT = """<h1 data-id="heading">Title</h1><ul><li data-id="first">First <strong>item</strong></li><li data-id="second">Second</li></ul><p data-id="paragraph">A paragraph.</p>"""


def deck(content: str = CONTENT, style: str = STYLE) -> str:
    return (
        '<!doctype html><html lang="en" data-deck-version="1"><head>'
        '<meta charset="utf-8"><title>Test &amp; deck</title>'
        f'<style>{style}</style></head><body><main data-deck>'
        f'<section data-slide="1" data-id="s1" data-layout="bullets">{content}</section>'
        '</main></body></html>'
    )


def element(root, element_id: str):
    return root.xpath('//*[@data-id=$element_id]', element_id=element_id)[0]


@pytest.mark.parametrize('fragment', [
    '<p data-id="p"/>Text',
    '<p data-id="p"><a href="https://example.test"/>Text</p>',
])
def test_self_closing_non_void_elements_are_html_input(fragment):
    with pytest.raises(DeckHTMLValidationError) as caught:
        apply_ops(deck(), [{'kind': 'set_text', 'id': 'paragraph', 'expected_text': 'A paragraph.', 'html': fragment}])
    assert caught.value.rule == 'html_input'


@pytest.mark.parametrize('fragment', ['<title>X</title>'])
def test_titles_outside_head_are_html_input(fragment):
    with pytest.raises(DeckHTMLValidationError) as caught:
        apply_ops(deck(), [{'kind': 'set_text', 'id': 'paragraph', 'expected_text': 'A paragraph.', 'html': fragment}])
    assert caught.value.rule == 'html_input'


def test_self_closing_void_elements_remain_valid():
    source = deck('<p data-id="p">Before<br/>After</p>').replace('<meta charset="utf-8">', '<meta charset="utf-8"/>')
    assert flatten_text(element(parse_deck(source), 'p')) == 'Before\nAfter'
    edited = apply_ops(deck(), [{'kind': 'set_text', 'id': 'paragraph', 'expected_text': 'A paragraph.', 'html': 'Before<br/>After'}])
    assert flatten_text(element(parse_deck(edited), 'paragraph')) == 'Before\nAfter'


def test_template_keeps_text_visible_and_empty_decorations():
    # Frozen CSS is the rendering contract; these declarations govern all saved decks.
    assert 'overflow:auto' in STYLE and 'overflow:hidden' not in STYLE
    assert 'section[data-layout="title"]{justify-content:safe center;' in STYLE
    assert 'section[data-layout="title"] h2,section[data-layout="title"] h3,section[data-layout="title"] a,section[data-layout="title"] th{color:#ffffff}' in STYLE
    for selector in ('section[data-slide]::before', 'h2::before', 'li::before'):
        assert selector + '{content:"";' in STYLE
    assert extract_deck_text(parse_deck(deck()))['slides'][0]['elements'][0]['text'] == 'Title'


def test_refusal_messages_match_frontend():
    source = (ROOT / 'apps/app/components/candidate/cowork/deck-editor.ts').read_text()
    body = source.split('export const DECK_REFUSAL_MESSAGES: Record<string, string> = {', 1)[1].split('\n}', 1)[0]
    messages = {key: json.loads(value) for key, value in re.findall(r'^  (\w+): ("(?:[^"\\]|\\.)*"),$', body, re.M)}
    assert messages
    assert REFUSAL_MESSAGES == messages


@pytest.mark.parametrize(('field', 'token'), [('family', '--deck-size-lg'), ('size', '--deck-accent'), ('weight', '--deck-font-serif')])
def test_font_tokens_belong_to_the_property(field, token):
    with pytest.raises(DeckHTMLValidationError, match='font_style'):
        apply_ops(deck(), [{'kind': 'set_font', 'id': 'paragraph', field: token}])
    property_name = {'family': 'font-family', 'size': 'font-size', 'weight': 'font-weight'}[field]
    assert_refused(deck(f'<p data-id="p" style="{property_name}:var({token})">Text</p>'), 'font_style', 'p')


@pytest.mark.parametrize(('style', 'rule'), [
    ('font-family:var(--deck-font-sans)/* content: attr(x); url(x) */', None),
    ("font-family:'content: attr(x); url(x)'", 'font_style'),
    ('content:&quot;&quot;', 'css_content'),
    ("content:'decorative'", 'css_content'),
    ("font-family:'unfinished", 'font_style'),
    ("font-family:'line\nbreak'", 'font_style'),
])
def test_inline_css_tokenizer_strings_comments_and_content(style, rule):
    source = deck(f'<p data-id="p" style="{style}">Text</p>')
    if rule:
        assert_refused(source, rule, 'p')
    else:
        assert flatten_text(element(parse_deck(source), 'p')) == 'Text'


def test_deck_markdown_projects_slides_lists_tables_and_notes():
    from app.core.deck_html import deck_html_to_markdown

    rendered = deck_html_to_markdown((FIXTURES / 'sample.html').read_text())
    assert rendered.startswith('## Slide 1: Q3 workforce plan\n\nHR and Finance leadership review')
    assert '## Slide 3: Headcount: 1,248 against a plan of 1,262' in rendered
    assert '- Net change: +21 FTE since 30 June (58 hires, 37 exits)' in rendered
    assert '| Department | Headcount | Q3 cost | Against plan |\n| --- | --- | --- | --- |' in rendered
    assert '| Operations | 742 | $14.8M | +2.1% |' in rendered
    assert '### Risks\n\n- Peak season needs 40 extra warehouse staff from November' in rendered
    assert 'Notes: Operations hiring ran two weeks behind plan' in rendered
    assert '<' not in rendered and 'data-id' not in rendered and '--deck-' not in rendered
    assert rendered.count('## Slide ') == 6


def test_deck_markdown_preserves_empty_slides_and_escapes_table_cells():
    from app.core.deck_html import deck_html_to_markdown

    assert deck_html_to_markdown(deck('')) == '## Slide 1'
    source = deck('<table><tr><th data-id="h">Label</th></tr>'
                  '<tr><td data-id="v">A | B<br>C &amp; D</td></tr></table>'
                  '<aside data-notes data-id="n">Check<br>again</aside>')
    assert deck_html_to_markdown(source) == (
        '## Slide 1\n\n| Label |\n| --- |\n| A \\| B C & D |\n\nNotes: Check\nagain'
    )


def assert_refused(source, rule, element_id=None, ops=None):
    with pytest.raises(DeckHTMLValidationError) as caught:
        if ops is None:
            parse_deck(source)
        else:
            apply_ops(source, ops)
    assert caught.value.rule == rule
    assert caught.value.element_id == element_id
    assert caught.value.op_kind == (ops[-1]["kind"] if ops else None)
    assert rule in str(caught.value)


@pytest.mark.parametrize(
    ("source", "rule", "element_id"),
    [
        pytest.param(deck().replace('</body>', '<main data-deck></main></body>'), 'deck_root', None, id='multiple-main'),
        pytest.param(deck().replace('<section ', '<div ').replace('</section>', '</div>'), 'content_model', 's1', id='main-child'),
        pytest.param(deck().replace('data-id="first"', 'data-id="first" srcset="a 1x"'), 'external_source', 'first', id='srcset'),
        pytest.param(deck().replace('<style>' + STYLE + '</style>', ''), 'style_count', None, id='missing-style'),
        pytest.param(deck('<p data-id="large">' + 'é' * 17000 + '</p>'), 'file_size', None, id='utf8-size'),
        pytest.param(deck().replace('<meta charset="utf-8">', '<meta http-equiv="refresh" content="0">'), 'forbidden_element', None, id='non-charset-meta'),
    ],
)
def test_validator_rules(source, rule, element_id):
    assert_refused(source, rule, element_id)


@pytest.mark.parametrize('href', ['javascript:alert(1)', 'data:text/html,hello', '/relative', '//example.org', '#heading'])
def test_link_schemes_are_limited(href):
    assert_refused(deck(f'<p data-id="link"><a href="{href}">Link</a></p>'), 'link_href', 'link')


@pytest.mark.parametrize('scheme', ['HTTPS'])
def test_link_schemes_accept_ascii_case_variants(scheme):
    assert flatten_text(element(parse_deck(deck(f'<p data-id="link"><a href="{scheme}:x@example.test">Link</a></p>')), 'link')) == 'Link'


def test_link_requires_href():
    assert_refused(deck('<p data-id="link"><a>Link</a></p>'), 'link_href', 'link')


def test_flattening_preserves_whitespace_decodes_entities_and_ignores_comments():
    root = parse_deck(deck('<p data-id="text"> A\n<strong>😀 &amp; <em>B</em></strong><br> C<!--ignored--> D<a href="mailto:a@example.org"> E</a> </p>'))
    text = flatten_text(element(root, 'text'))
    assert text == ' A\n😀 & B\n C D E '
    assert len(text.encode('utf-16-le')) // 2 == len(text) + 1


def test_extractor_shape_order_title_notes_and_nulls():
    root = parse_deck(deck('<div><p data-id="p">Before</p><h3 data-id="h">A<br>title</h3></div><aside data-notes data-id="n">N<strong>otes</strong></aside>'))
    assert extract_deck_text(root) == {
        'version': 'deck_text_v1', 'title': 'Test & deck',
        'slides': [{'number': 1, 'id': 's1', 'layout': 'bullets', 'title': 'A\ntitle',
                    'elements': [{'id': 'p', 'tag': 'p', 'text': 'Before'}, {'id': 'h', 'tag': 'h3', 'text': 'A\ntitle'}],
                    'notes': 'Notes'}],
    }
    slide = extract_deck_text(parse_deck(deck('').replace(' data-layout="bullets"', '')))['slides'][0]
    assert slide == {'number': 1, 'id': 's1', 'layout': None, 'title': None, 'elements': [], 'notes': None}


def test_sample_projection_is_pinned_and_shared():
    expected = (FIXTURES / 'sample.deck_text_v1.json').read_bytes()
    assert extract_deck_text(parse_deck((FIXTURES / 'sample.html').read_bytes())) == json.loads(expected)
    assert (FRONTEND_FIXTURES / 'sample.deck_text_v1.json').read_bytes() == expected
    assert len(json.loads(expected)['slides']) == 6


def test_serialization_is_stable_after_parse_and_twice_in_place():
    source = deck('<p data-id=paragraph>A&nbsp;B &minus; C<br/>D &amp; E</p>')
    root = parse_deck(source)
    first = serialize_deck(root)
    assert serialize_deck(root) == first
    assert serialize_deck(parse_deck(first)) == first
    assert first.startswith(b'<!DOCTYPE html>\n')
    assert '<p data-id="paragraph">A\u00a0B − C<br>D &amp; E</p>'.encode() in first
    assert b'<main data-deck>' in first


def test_set_text_changes_only_target_subtree_and_preserves_tail():
    before = canonicalize_deck(deck())
    after = apply_ops(before, [{'kind': 'set_text', 'id': 'first', 'html': 'New <em>😀</em><br>text', 'expected_text': 'First item'}])
    new = parse_deck(after)
    assert flatten_text(element(new, 'first')) == 'New 😀\ntext'
    assert before.replace(b'First <strong>item</strong>', b'New <em>\xf0\x9f\x98\x80</em><br>text') == after


@pytest.mark.parametrize(
    ('op', 'rule', 'element_id'),
    [
        ({'kind': 'set_text', 'id': 'missing', 'html': '', 'expected_text': ''}, 'missing_target', 'missing'),
        ({'kind': 'set_text', 'id': 's1', 'html': '', 'expected_text': ''}, 'text_target', 's1'),
        ({'kind': 'set_text', 'id': 'first', 'html': '<span>no</span>', 'expected_text': 'First item'}, 'inline_markup', 'first'),
        ({'kind': 'set_text', 'id': 'first', 'html': '<p data-id="nested">no</p>', 'expected_text': 'First item'}, 'inline_markup', 'first'),
        ({'kind': 'set_text', 'id': 'first', 'html': '<script>bad</script>', 'expected_text': 'First item'}, 'forbidden_element', 'first'),
        ({'kind': 'set_text', 'id': 'first', 'html': '<a href="javascript:bad">bad</a>', 'expected_text': 'First item'}, 'link_href', 'first'),
        ({'kind': 'set_text', 'id': 'first', 'html': '<strong onclick="bad">bad</strong>', 'expected_text': 'First item'}, 'event_attribute', 'first'),
        ({'kind': 'set_text', 'id': 'first', 'html': 'New', 'expected_text': 'Stale'}, 'expected_text', 'first'),
        ({'kind': 'set_font', 'id': 'first', 'family': '--deck-unknown'}, 'undeclared_token', 'first'),
        ({'kind': 'insert_sibling', 'after_id': 'heading', 'new_id': 'new', 'html': ''}, 'sibling_target', 'heading'),
        ({'kind': 'insert_sibling', 'after_id': 'first', 'new_id': 'second', 'html': ''}, 'duplicate_id', 'second'),
        ({'kind': 'insert_sibling', 'after_id': 'first', 'new_id': 'Bad_id', 'html': ''}, 'invalid_id', None),
        ({'kind': 'insert_sibling', 'after_id': 'first', 'new_id': 'new', 'html': '<div>bad</div>'}, 'inline_markup', 'new'),
    ],
)
def test_op_refusals(op, rule, element_id):
    assert_refused(deck(), rule, element_id, [op])


def test_set_text_allows_empty_content():
    result = apply_ops(deck(), [{'kind': 'set_text', 'id': 'first', 'html': '', 'expected_text': 'First item'}])
    assert flatten_text(element(parse_deck(result), 'first')) == ''


def test_set_font_sets_tokens_preserves_other_properties_and_removes_empty_style():
    result = apply_ops(deck(), [{'kind': 'set_font', 'id': 'first', 'family': '--deck-font-serif', 'size': '--deck-size-lg', 'weight': '--deck-weight-bold'}])
    root = parse_deck(result)
    assert element(root, 'first').get('style') == 'font-family:var(--deck-font-serif);font-size:var(--deck-size-lg);font-weight:var(--deck-weight-bold)'
    partial = apply_ops(result, [{'kind': 'set_font', 'id': 'first', 'size': None}])
    assert element(parse_deck(partial), 'first').get('style') == 'font-family:var(--deck-font-serif);font-weight:var(--deck-weight-bold)'
    cleared = apply_ops(partial, [{'kind': 'set_font', 'id': 'first', 'family': None, 'weight': None}])
    assert 'style' not in element(parse_deck(cleared), 'first').attrib
    assert cleared == canonicalize_deck(deck())


def test_set_font_rejects_token_declared_outside_root():
    source = deck(style=STYLE + 'p{--deck-local:32px}')
    assert_refused(source, 'stylesheet_template')


@pytest.mark.parametrize(('after_id', 'tag'), [('first', 'li'), ('paragraph', 'p')])
def test_insert_sibling_matches_tag_and_preserves_existing_bytes(after_id, tag):
    before = canonicalize_deck(deck())
    result = apply_ops(before, [{'kind': 'insert_sibling', 'after_id': after_id, 'new_id': 'new', 'html': '<strong>New</strong><br>text'}])
    root = parse_deck(result)
    inserted = element(root, 'new')
    assert inserted.tag == tag
    assert inserted.getprevious() is element(root, after_id)
    assert flatten_text(inserted) == 'New\ntext'
    assert result.replace(html.tostring(inserted, encoding='utf-8', with_tail=False), b'') == before


@pytest.mark.parametrize('target', ['first', 'paragraph'])
def test_delete_element_preserves_every_other_byte(target):
    before = canonicalize_deck(deck().replace('</li>', '</li>\n  '))
    root = parse_deck(before)
    expected = before.replace(html.tostring(element(root, target), encoding='utf-8', with_tail=False), b'')
    assert apply_ops(before, [{'kind': 'delete_element', 'id': target}]) == expected


def test_delete_refuses_last_li_of_its_own_list():
    source = deck('<ul><li data-id="only">One</li></ul><ul><li data-id="other">Other</li></ul>')
    assert_refused(source, 'last_list_item', 'only', [{'kind': 'delete_element', 'id': 'only'}])


def test_deleted_ids_cannot_be_reused_in_one_transaction():
    ops = [
        {'kind': 'delete_element', 'id': 'first'},
        {'kind': 'insert_sibling', 'after_id': 'second', 'new_id': 'first', 'html': 'Reused'},
    ]
    assert_refused(deck(), 'duplicate_id', 'first', ops)


def test_ops_are_sequential_and_atomic_and_enforce_size_after_writes():
    source = canonicalize_deck(deck())
    ops = [
        {'kind': 'set_text', 'id': 'first', 'html': 'Updated', 'expected_text': 'First item'},
        {'kind': 'set_text', 'id': 'first', 'html': 'Again', 'expected_text': 'Updated'},
    ]
    result = apply_ops(source, ops)
    assert flatten_text(element(parse_deck(result), 'first')) == 'Again'
    ops.append({'kind': 'set_text', 'id': 'first', 'html': 'é' * 17000, 'expected_text': 'Again'})
    with pytest.raises(DeckHTMLValidationError) as caught:
        apply_ops(source, ops)
    assert caught.value.rule == 'file_size'
    assert caught.value.op_kind is None


@pytest.mark.parametrize('css', [
    pytest.param(r'p{background:\75 rl(https://example.org/a)}', id='escaped-url'),
    pytest.param('p{background:image-set("https://example.org/a" 1x)}', id='image-set'),
    pytest.param(r'p{background:im\61 ge-set("https://example.org/a" 1x)}', id='escaped-image-set'),
])
def test_stylesheet_refuses_decoded_external_resources(css):
    assert_refused(deck(style=STYLE + css), 'unsafe_css')


@pytest.mark.parametrize('markup', ['<body>lost wrapper</body>', '<meta charset="utf-8">', '<!--ok--><script>bad</script>'])
def test_set_text_cannot_hide_disallowed_elements_in_parser_recovery(markup):
    with pytest.raises(DeckHTMLValidationError) as caught:
        apply_ops(deck(), [{'kind': 'set_text', 'id': 'first', 'html': markup, 'expected_text': 'First item'}])
    assert caught.value.element_id == 'first'
    assert caught.value.op_kind == 'set_text'


def test_set_text_keeps_whitespace_only_content_and_inline_comment_tails():
    for markup, expected in [('  \n ', '  \n '), (' <!--comment--> tail<br> ', '  tail\n ')]:
        output = apply_ops(deck(), [{'kind': 'set_text', 'id': 'first', 'html': markup, 'expected_text': 'First item'}])
        assert flatten_text(element(parse_deck(output), 'first')) == expected


def test_canonical_output_size_is_checked_even_when_source_fits():
    base = deck('<p data-id="text"></p>')
    source = base.replace('</p>', 'x' * (32768 - len(base.encode())) + '</p>')
    assert len(source.encode()) == 32768
    # The fixed doctype adds a newline to this compact source.
    assert_refused(source, 'file_size')


@pytest.mark.parametrize('target', ['heading', 's1'])
def test_insert_and_delete_only_accept_li_and_p(target):
    source = deck(CONTENT + '<table><tr><td data-id="cell">Cell</td></tr></table><aside data-notes data-id="notes">Notes</aside>')
    for op in [
        {'kind': 'insert_sibling', 'after_id': target, 'new_id': 'new', 'html': ''},
        {'kind': 'delete_element', 'id': target},
    ]:
        assert_refused(source, 'sibling_target', target, [op])


@pytest.mark.parametrize('operation', [
    {'kind': 'unknown', 'id': 'first'},
    {'kind': 'set_text', 'id': 'first', 'html': ''},
    {'kind': 'set_text', 'id': 'first', 'html': 1, 'expected_text': 'First item'},
    {'kind': 'set_font', 'id': 'first', 'size': ['--deck-size-lg']},
])
def test_malformed_operations_have_typed_errors(operation):
    with pytest.raises(DeckHTMLValidationError) as caught:
        apply_ops(deck(), [operation])
    assert caught.value.op_kind == operation['kind']
    assert caught.value.element_id == 'first'


def test_empty_li_keeps_its_closing_tag_and_tail_through_canonical_roundtrip():
    source = deck('<ul><li data-id="empty"></li>\n  </ul>')
    first = canonicalize_deck(source)
    assert b'<li data-id="empty"></li>\n  </ul>' in first
    assert canonicalize_deck(first) == first
    assert flatten_text(element(parse_deck(first), 'empty')) == ''


def test_every_inline_font_declaration_must_use_a_token():
    source = deck().replace('data-id="first"', 'data-id="first" style="font-size:20px;font-size:var(--deck-size-lg)"')
    assert_refused(source, 'font_style', 'first')


@pytest.mark.parametrize('css', [
    pytest.param('p::before{content:"/*"}p{background:url(https://evil.example/a.png)}p::after{content:"*/"}', id='url-hidden-by-string'),
    pytest.param('@charset "/*";@import "https://evil.example/x.css";' + STYLE + 'p::after{content:"*/"}', id='import-hidden-by-string'),
    pytest.param(r'p{background:\55 RL(https://evil.example/a.png)}', id='uppercase-escape'),
    pytest.param(r'p{background:url\(https://evil.example/a.png)}', id='escaped-parenthesis'),
    pytest.param('p{background:\\75\r\nrl(https://evil.example/a.png)}', id='hex-escape-crlf'),
    pytest.param(r'@\69mport "https://evil.example/x.css";', id='escaped-import'),
    pytest.param(r'p{--deck-bad:\3c}', id='escaped-less-than'),
    pytest.param('p{background:-webkit-image-set("https://evil.example/a.png" 1x)}', id='webkit-image-set'),
    pytest.param('/* unfinished', id='unterminated-comment'),
    pytest.param('p::before{content:"unfinished}', id='unterminated-string'),
    pytest.param('p::before{content:"a\n}section[data-slide]{aspect-ratio:4/3}q{content:"}', id='raw-newline-string'),
    pytest.param('section[data-slide]{aspect-ratio:4/3 !important;aspect-ratio:16/9}', id='important-ratio-override'),
    pytest.param('aside[data-notes]{display:block !important;display:none}', id='important-notes-override'),
    pytest.param(r'p{color:red !/**/\69mportant}', id='escaped-important'),
])
def test_css_tokenizer_refusals(css):
    assert_refused(deck(style=STYLE + css), 'control_character' if '\r' in css else 'unsafe_css')


def test_stylesheet_comment_does_not_create_code_tokens():
    source = deck(style=STYLE + '/* url(x) @import "x" !important */')
    assert canonicalize_deck(canonicalize_deck(source)) == canonicalize_deck(source)


@pytest.mark.parametrize('newline', ['&#13;', '\r', '\r\n'])
def test_carriage_returns_are_control_character_refusals(newline):
    source = deck(f'<p data-id="text" class="a{newline}b">x{newline}<strong>y{newline}z</strong>{newline}end</p>')
    assert_refused(source, 'control_character')


def test_set_text_refuses_character_reference_cr():
    with pytest.raises(DeckHTMLValidationError, match='control_character'):
        apply_ops(deck(), [{'kind': 'set_text', 'id': 'first', 'html': 'x&#13;y', 'expected_text': 'First item'}])


@pytest.mark.parametrize('codepoint', [0x01, 0x0c])
def test_c0_controls_are_refused(codepoint):
    assert_refused(deck(f'<p data-id="text">a{chr(codepoint)}b</p>'), 'control_character')


def test_decoded_control_character_is_refused():
    assert_refused(deck('<p data-id="text">a&#1;b</p>'), 'control_character')


@pytest.mark.parametrize('outside', ['<p data-id="z">late</p>', 'trailing text'])
@pytest.mark.parametrize('side', ['before', 'after'])
def test_content_outside_html_is_refused(outside, side):
    source = outside + deck() if side == 'before' else deck() + outside
    assert_refused(source, 'html_input' if side == 'before' else 'document_siblings')


@pytest.mark.parametrize('preceding', [False, True])
def test_validate_deck_refuses_non_comment_root_siblings(preceding):
    root = html.document_fromstring(deck() + '<p data-id="z">late</p>')
    if preceding:
        root = root.getnext()
    with pytest.raises(DeckHTMLValidationError, match='document_siblings'):
        validate_deck(root)


@pytest.mark.parametrize('content', [
    pytest.param('<tr><td data-id="a">A</td></tr>', id='tr-outside-table'),
    pytest.param('<ul><th data-id="a">A</th></ul>', id='th-in-ul'),
    pytest.param('<table><tr><td data-id="a">A</td></tr><p data-id="b">B</p></table>', id='p-in-table'),
    pytest.param('<table><thead><td data-id="a">A</td></thead></table>', id='td-in-thead'),
    pytest.param('<table><tr><p data-id="a">A</p></tr></table>', id='p-in-tr'),
    pytest.param('<figure><div></div></figure>', id='div-in-figure'),
    pytest.param('<h1 data-id="a"><div></div></h1>', id='wrapper-in-text'),
    pytest.param('<h1 data-id="a"><h2 data-id="b">B</h2></h1>', id='text-in-text'),
])
def test_content_model_refusals(content):
    with pytest.raises(DeckHTMLValidationError) as caught:
        parse_deck(deck(content))
    assert caught.value.rule == 'content_model'


def test_content_model_accepts_figure_and_nested_containers():
    root = parse_deck(deck('<div><div><ol><li data-id="a">A</li></ol></div>'
                           '<figure><figcaption data-id="caption">Caption</figcaption></figure></div>'))
    assert [item['id'] for item in extract_deck_text(root)['slides'][0]['elements']] == ['a', 'caption']


@pytest.mark.parametrize('wrapper,tag', [
    ('{}', 'li'),
    ('{}', 'figcaption'),
    ('<div>{}</div>', 'li'),
])
def test_text_elements_require_their_structural_parent(tag, wrapper):
    assert_refused(deck(wrapper.format(f'<{tag} data-id="a">A</{tag}>')), 'content_model', 'a')


def test_notes_require_direct_slide_parent():
    assert_refused(deck('<div><aside data-notes data-id="notes">Notes</aside></div>'), 'content_model', 'notes')


def test_authored_text_outside_slide_reports_placement():
    with pytest.raises(DeckHTMLValidationError, match='element_placement'):
        deck_html.canonicalize_authored_deck(deck().replace('</main>', '</main><p>Outside</p>'))


def test_markdown_headings_replace_breaks_with_spaces():
    assert deck_html.deck_html_to_markdown(deck('<h1 data-id="a">Line<br>two</h1><h2 data-id="b">More<br>text</h2>')) == '## Slide 1: Line two\n\n### More text'


def test_markdown_includes_every_sample_text_element():
    source = (FIXTURES / 'sample.html').read_bytes()
    rendered = deck_html.deck_html_to_markdown(source)
    for slide in extract_deck_text(parse_deck(source))['slides']:
        for item in slide['elements']:
            assert item['text'].replace('\n', ' ') in rendered
        if slide['notes']:
            assert slide['notes'] in rendered


def test_apply_ops_accepts_200_operations():
    result = apply_ops(deck(), [{'kind': 'set_font', 'id': 'first', 'size': '--deck-size-lg'}] * 200)
    assert element(parse_deck(result), 'first').get('style') == 'font-size:var(--deck-size-lg)'


def test_apply_ops_refuses_201_operations():
    with pytest.raises(DeckHTMLValidationError, match='op_count'):
        apply_ops(deck(), [{'kind': 'set_font', 'id': 'first', 'size': '--deck-size-lg'}] * 201)


@pytest.mark.parametrize('charset', ['UtF-8'])
def test_meta_charset_is_case_insensitive(charset):
    assert canonicalize_deck(deck().replace('charset="utf-8"', f'charset="{charset}"'))


@pytest.mark.parametrize('op', [
    {'kind': 'set_text', 'id': 'first', 'html': 'New', 'expected_text': 'First item', 'extra': True},
    {'kind': 'set_font', 'id': 'first', 'font_size': '--deck-size-lg'},
    {'kind': 'set_font', 'id': 'first'},
    {'kind': 'insert_sibling', 'after_id': 'first', 'new_id': 'new', 'html': 'New', 'extra': True},
    {'kind': 'delete_element', 'id': 'first', 'extra': True},
    {'kind': 'unknown', 'id': 'first'},
])
def test_operation_shape_refusals(op):
    assert_refused(deck(), 'op_shape', 'first', [op])


@pytest.mark.parametrize('attribute', [
    'lang="en"',
    'data-deck',
    'colspan="2"',
    'href="https://example.org"',
])
def test_attributes_are_refused_on_the_wrong_element(attribute):
    assert_refused(deck(f'<p data-id="a" {attribute}>A</p>'), 'forbidden_attribute', 'a')


def test_href_is_refused_on_inline_marks():
    assert_refused(deck('<p data-id="a"><strong href="https://example.org">A</strong></p>'), 'forbidden_attribute', 'a')


def test_href_escaping_and_quote_style_have_a_canonical_encoding():
    source = deck('<p data-id="a"><a href="https://example.org/a b/é?q=&quot;x&quot;">A</a></p>')
    canonical = canonicalize_deck(source)
    assert b'https://example.org/a%20b/%C3%A9?q="x"' in canonical
    assert b"href='" in canonical
    assert canonicalize_deck(canonical) == canonical



def test_post_batch_failure_has_no_operation_kind():
    source = canonicalize_deck(deck())
    ops = [
        {'kind': 'set_text', 'id': 'first', 'html': 'é' * 9000, 'expected_text': 'First item'},
        {'kind': 'set_text', 'id': 'second', 'html': 'é' * 9000, 'expected_text': 'Second'},
        {'kind': 'delete_element', 'id': 'paragraph'},
    ]
    with pytest.raises(DeckHTMLValidationError) as caught:
        apply_ops(source, ops)
    assert caught.value.rule == 'file_size'
    assert caught.value.op_kind is None


@pytest.mark.parametrize('location', ['text', 'tail', 'attribute', 'style'])
def test_validation_refuses_cr_without_mutating_tree(location):
    root = parse_deck(deck())
    node = element(root, 'paragraph')
    if location == 'attribute':
        node.set('class', 'x\ry')
    elif location == 'style':
        root.find('head/style').text += '/* x\ry */'
    else:
        setattr(node, location, 'x\ry')
    before = html.tostring(root)
    with pytest.raises(DeckHTMLValidationError) as caught:
        validate_deck(root)
    assert caught.value.rule == 'control_character'
    assert html.tostring(root) == before


def test_validation_does_not_mutate_empty_text_nodes():
    root = html.document_fromstring(deck('<ul><li data-id="empty"></li></ul>'))
    before = html.tostring(root)
    validate_deck(root)
    assert element(root, 'empty').text is None
    assert html.tostring(root) == before


@pytest.mark.parametrize(('content', 'rule', 'element_id'), [
    ('<strong>Outside</strong>', 'element_placement', None),
    ('<div><section data-slide="2" data-id="nested"></section></div>', 'slide_structure', 'nested'),
    ('<div><li>Outside</li></div>', 'content_model', None),
])
def test_placement_rule_precedence(content, rule, element_id):
    assert_refused(deck(content), rule, element_id)


@pytest.mark.parametrize('function', [
    '\u00a0url(',
    '\u200burl(',
    r'\a0 url(',
    r'\200b url(',
    'src(',
    'image(',
    'xexpression(',
    'ur/**/l(',
    r'\7/**/5 rl(',
])
def test_refused_function_suffixes_and_comment_joins(function):
    assert_refused(deck(style=STYLE + f'p{{background:{function}"https://example.org/a")}}'),
                   'control_character' if '\u200b' in function else 'unsafe_css')


@pytest.mark.parametrize('css', [
    'p::before{content:"<"}',
    '/* < */',
])
def test_less_than_is_refused_everywhere_in_stylesheet(css):
    assert_refused(deck(style=STYLE + css), 'unsafe_css')


def test_comments_after_identifiers_preserve_required_declarations():
    source = deck(style=STYLE.replace(':root{', ':root/**/{').replace('16/9}', '16/9/**/}').replace('none}', 'none/**/}'))
    canonical = canonicalize_deck(source)
    assert canonicalize_deck(canonical) == canonical


@pytest.mark.parametrize('fixture', ['empty'])
def test_serialization_has_explicit_end_tags_and_safe_attribute_quotes(fixture):
    source = ((FIXTURES / fixture).read_text() if fixture != 'empty' else deck(
        '<h1 data-id="h1"></h1><h2 data-id="h2"></h2><h3 data-id="h3"></h3>'
        '<p data-id="p"></p><ul><li data-id="li"></li></ul>'
        '<table><tr><td data-id="td"></td><th data-id="th"></th></tr></table>'
        '<table><thead></thead><tbody></tbody><tr></tr></table>'
        '<figure><figcaption data-id="caption"></figcaption></figure>'
        '<aside data-notes data-id="notes"></aside>'
    ))
    root = parse_deck(source)
    root.set('class', 'plain single\' double"')
    root.find('body').set('class', 'double"')

    class ExplicitTags(HTMLParser):
        def __init__(self):
            super().__init__()
            self.stack = []
            self.tags = Counter()
            self.ids = set()
            self.single_quotes = 0

        def handle_starttag(self, tag, attrs):
            self.tags[tag] += 1
            self.ids.update(value for name, value in attrs if name == 'data-id')
            if tag not in {'meta', 'br'}:
                self.stack.append(tag)
            for match in re.finditer(r'\s[\w-]+=("[^"]*"|\x27[^\x27]*\x27)', self.get_starttag_text()):
                quoted = match.group(1)
                if quoted.startswith("'"):
                    self.single_quotes += 1
                    assert '"' in quoted

        def handle_endtag(self, tag):
            assert self.stack.pop() == tag

        def handle_startendtag(self, tag, attrs):
            assert tag in {'meta', 'br'}
            self.handle_starttag(tag, attrs)

    serialized = serialize_deck(root).decode()
    scanner = ExplicitTags()
    scanner.feed(serialized)
    scanner.close()
    assert scanner.stack == []
    assert scanner.single_quotes > 0
    assert scanner.tags == Counter(node.tag for node in root.iter() if isinstance(node.tag, str))
    assert scanner.ids == {node.get('data-id') for node in root.iter() if node.get('data-id')}
    assert canonicalize_deck(serialized).decode() == serialized
