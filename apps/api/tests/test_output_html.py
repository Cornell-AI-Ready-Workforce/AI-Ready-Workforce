"""output_html_v1 behavior the parity corpus does not pin: refusal locations,
Assistant violation lists, operation kinds, and the exact size boundary."""

import json
from pathlib import Path

import pytest

from app.content.output_html_rules import (
    MAX_BYTES,
    OutputHTMLValidationError,
)
from app.core.output_html import (
    canonicalize_output,
    parse_output,
    validate_output,
)
from app.core.output_html_operations import (
    apply_ops,
)
from output_html_helpers import doc, refusal

CORPUS = {case['name']: case for case in json.loads(
    (Path(__file__).parent / 'fixtures/output_validator_corpus.json').read_text())}


@pytest.mark.parametrize(('source', 'expected'), [
    (doc('<p data-id="p1">x</p>', 'p{position:absolute}'),
     {'rule': 'css_overlay', 'element_id': None, 'detail': 'position:absolute', 'hint': 'static'}),
    (doc('<p data-id="p1" style="color:#000">x</p>'),
     {'rule': 'color_literal', 'element_id': 'p1', 'detail': 'color:#000', 'hint': 'var(--doc-fg)'}),
    (doc('<p data-id="p1"><b>x</b></p>'),
     {'rule': 'forbidden_element', 'element_id': 'p1', 'detail': 'b', 'hint': 'strong'}),
    (doc('<p data-id="p1" id="x">x</p>'),
     {'rule': 'forbidden_attribute', 'element_id': 'p1', 'detail': 'id', 'hint': 'data-id'}),
    (doc('<p data-id="Bad">x</p>'),
     {'rule': 'invalid_id', 'element_id': None, 'detail': 'data-id', 'hint': None}),
    (doc('<p>x</p>').replace('data-doc-version="1" ', ''),
     {'rule': 'doc_version', 'element_id': None, 'detail': 'data-doc-version', 'hint': '1'}),
])
def test_refusals_carry_nullable_locations(source, expected):
    error = refusal(source)
    assert error.diagnostic() == expected
    # Location fields can quote candidate CSS, so the log line names only the rule.
    assert str(error) == f"output_html: {expected['rule']}"


def test_assistant_mode_lists_up_to_ten_further_violations():
    source = doc('<p data-id="p1" hidden>x</p>', ''.join(f'.c{index}{{z-index:{index}}}' for index in range(12)))
    first = refusal(source)
    collected = refusal(source, collect=True)
    assert collected.rule == first.rule == 'css_overlay'
    assert [item['detail'] for item in collected.violations] == ['hidden', *[f'z-index:{index}' for index in range(1, 10)]]
    assert all(set(item) == {'rule', 'element_id', 'detail', 'hint'} for item in collected.violations)
    assert first.violations == []


def test_assistant_mode_reports_rules_from_later_phases():
    source = doc('<div>stray</div><p data-id="p1" onclick="x()">x</p><p>y</p>', 'p{order:1}')
    collected = refusal(source, collect=True)
    assert [collected.rule] + [item['rule'] for item in collected.violations] == [
        'css_reorder', 'event_attribute', 'element_placement', 'missing_id']


def test_operation_refusals_name_their_kind_and_post_batch_refusals_do_not():
    base = CORPUS['op-set-text-chart-value']['base_html']
    with pytest.raises(OutputHTMLValidationError) as caught:
        apply_ops(base, [{'kind': 'delete_row', 'id': 'th'}])
    assert (caught.value.rule, caught.value.op_kind, caught.value.element_id) == ('row_target', 'delete_row', 'th')
    with pytest.raises(OutputHTMLValidationError) as caught:
        apply_ops(base, [{'kind': 'set_text', 'id': 'cr1b', 'expected_text': '2.31', 'html': 'n/a'}])
    assert (caught.value.rule, caught.value.op_kind, caught.value.element_id) == ('chart_value', None, 'cr1b')
    with pytest.raises(OutputHTMLValidationError) as caught:
        apply_ops(base, [{'kind': 'set_text', 'id': 'gone', 'expected_text': '', 'html': ''}])
    assert caught.value.diagnostic() == {'rule': 'unknown_element', 'element_id': None, 'detail': None,
                                         'hint': None}


def test_size_guard_accepts_exactly_the_limit():
    shell = doc('<p data-id="p1">{}</p>')
    filler = MAX_BYTES - len(canonicalize_output(shell.format('')))
    assert len(canonicalize_output(shell.format('x' * filler))) == MAX_BYTES
    assert refusal(shell.format('x' * (filler + 1))).diagnostic() == {
        'rule': 'file_size', 'element_id': None, 'detail': None, 'hint': None}


def test_validation_does_not_mutate_the_tree():
    root = parse_output(doc('<ul><li data-id="l1"></li></ul>'))
    item = root.find('.//li')
    validate_output(root)
    assert item.text is None


@pytest.mark.parametrize(('field', 'value'), [('family', 'var(--f)'), ('size', 9), ('weight', 450)])
def test_set_font_refusals_name_the_target(field, value):
    base = CORPUS['op-set-text-chart-value']['base_html']
    with pytest.raises(OutputHTMLValidationError) as caught:
        apply_ops(base, [{'kind': 'set_font', 'id': 'p1', field: value}])
    assert (caught.value.rule, caught.value.element_id, caught.value.detail) == ('font_style', 'p1', field)


@pytest.mark.parametrize('collect', [False, True])
def test_deep_at_rule_nesting_is_a_refusal(collect):
    source = doc('<p data-id="p1">x</p>', '@media all{' * 1200 + 'p{color:var(--doc-fg)}' + '}' * 1200)
    assert refusal(source, collect=collect).rule == 'css_at_rule'


def test_extraction_reports_logical_columns_and_row_groups():
    from app.core.output_html_text import extract_output_text

    table = extract_output_text(parse_output(CORPUS['table-span-two-tbody']['input_html']))['body'][0]
    assert [(row['group'], [(cell['column'], cell['colspan'], cell['rowspan']) for cell in row['cells']])
            for row in table['rows']] == [(0, [(0, 1, 2), (1, 1, 1)]), (0, [(1, 1, 1)]), (1, [(0, 1, 1), (1, 1, 1)])]


def test_sparse_spanned_table_is_refused_before_projection():
    wide = '<tr data-id="w">' + ''.join(f'<td data-id="c{index}"></td>' for index in range(2000)) + '</tr>'
    rows = ''.join(f'<tr data-id="r{index}"><td data-id="a{index}" colspan="1000"></td><td data-id="b{index}">x</td>'
                   '</tr>' for index in range(2000))
    # Projecting every colspan against the 2,000-column row would emit 4 million cells.
    assert refusal(doc(f'<table>{wide}{rows}</table>')).rule == 'table_size'


def test_largest_span_renders_in_bounded_memory():
    import tracemalloc
    from app.core.output_html_text import extract_output_text, render_output_markdown

    root = parse_output(CORPUS['table-span-huge-area-within-limit']['input_html'])
    tracemalloc.start()
    try:
        markdown = render_output_markdown(extract_output_text(root))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert markdown.count('|') == 2 * 1001
    assert peak < 2_000_000


def test_assistant_mode_survives_an_invalid_span():
    source = doc('<table><tr data-id="r"><td data-id="a" colspan="}x">1</td></tr></table>')
    assert refusal(source, collect=True).rule == 'forbidden_attribute'
