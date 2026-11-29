"""Assistant refusals give each broken rule a place before repeated diagnostics."""

import pytest

from app.content.formats import canonical_write
from app.content.formats.output_html_v1 import OutputContentError
from app.content.formats.refusals import assistant_write_code, output_refusal_fields
from app.content.output_html_rules import MAX_VIOLATIONS
from output_html_helpers import doc, refusal


def mixed_faults():
    body = '<section data-id="wrapper"></section>'
    body += ''.join(f'<p data-id="p{index}"><code>x</code></p>' for index in range(12))
    body += ('<ul><li data-id="outer">A<ul><li data-id="inner">B</li></ul></li></ul>'
             '<table><tr><td data-id="cell">C</td></tr></table><h2>Heading</h2>')
    return doc(body, '.cards{display:grid}')


def test_one_fault_per_other_rule_precedes_repeats_in_the_refusal_fields():
    source = mixed_faults()
    first = refusal(source)
    collected = refusal(source, collect=True)
    assert collected.diagnostic() == first.diagnostic() == {
        'rule': 'css_reorder', 'element_id': None, 'detail': 'display:grid', 'hint': None,
    }
    assert [item['rule'] for item in collected.violations] == [
        'structural_id', 'forbidden_element', 'content_model', 'missing_id',
        *(['forbidden_element'] * 6),
    ]
    assert [item['element_id'] for item in collected.violations] == [
        'wrapper', 'p0', 'outer', None, 'p1', 'p2', 'p3', 'p4', 'p5', 'p6',
    ]
    with pytest.raises(OutputContentError) as caught:
        canonical_write(source, {'content_mode': 'output_html_v1'})
    assert assistant_write_code(caught.value, source) == 'output_contract_violation:css_reorder; element_id=None'
    wrapped = RuntimeError('compile refused')
    wrapped.__cause__ = caught.value
    assert output_refusal_fields(wrapped) == output_refusal_fields(collected)


def test_fifteen_faults_of_one_rule_still_fill_the_limit():
    source = doc(''.join(f'<p data-id="p{index}"><code>x</code></p>' for index in range(15)))
    collected = refusal(source, collect=True)
    assert collected.rule == 'forbidden_element'
    assert len(collected.violations) == MAX_VIOLATIONS
    assert [item['rule'] for item in collected.violations] == ['forbidden_element'] * MAX_VIOLATIONS
    assert [item['element_id'] for item in collected.violations] == [f'p{index}' for index in range(1, 11)]


def test_more_distinct_rules_than_places_keeps_only_the_first_rules(monkeypatch):
    from app.content import output_html_rules
    from app.core import output_html

    body = ('<section data-id="wrapper"></section><p data-id="a"><code>x</code></p>'
            '<p data-id="b" hidden>x</p><p data-id="c" onclick="x">x</p>'
            '<p data-id="Bad">x</p><h2>No id</h2>'
            '<ul><li data-id="outer">A<ul><li data-id="inner">B</li></ul></li></ul>'
            '<p data-id="dup">x</p><p data-id="dup">y</p><div>Stray text</div>'
            '<p data-id="paint" style="color:#000">x</p>')
    source = doc(body, '.cards{display:grid} p{z-index:1} @import url(x);')
    # A larger diagnostic window proves this real document exceeds the normal distinct-rule cap.
    with monkeypatch.context() as expanded:
        expanded.setattr(output_html_rules, 'MAX_VIOLATIONS', 100)
        all_faults = refusal(source, collect=True)
    other_rules = list(dict.fromkeys(item['rule'] for item in all_faults.violations
                                    if item['rule'] != all_faults.rule))
    assert len(other_rules) > MAX_VIOLATIONS
    checks = output_html_rules.Checks(collect=True)
    monkeypatch.setattr(output_html, 'Checks', lambda collect: checks)
    collected = refusal(source, collect=True)
    assert collected.diagnostic() == all_faults.diagnostic()
    assert list(checks.rules) == other_rules[:MAX_VIOLATIONS]
    assert [item['rule'] for item in collected.violations] == other_rules[:MAX_VIOLATIONS]


@pytest.mark.parametrize(('source', 'rule'), [
    (doc('<p data-id="p">x</p>').replace('data-doc-version="1"', 'data-doc-version="2"'), 'doc_version'),
    (doc('<p data-id="p">x</p>').replace('data-profile="document"', 'data-profile="email"'), 'email_structure'),
])
def test_root_and_profile_refusals_report_alone(source, rule):
    first = refusal(source)
    collected = refusal(source, collect=True)
    assert collected.diagnostic() == first.diagnostic()
    assert collected.rule == rule
    assert collected.violations == []
    with pytest.raises(OutputContentError) as caught:
        canonical_write(source, {'content_mode': 'output_html_v1'})
    assistant_write_code(caught.value, source)
    assert output_refusal_fields(caught.value)['violations'] == []


def test_a_late_chart_and_table_rule_survives_many_early_repeats():
    body = ''.join(f'<p data-id="p{index}"><code>x</code></p>' for index in range(100))
    body += ('<figure data-chart="bar"><figcaption data-id="caption">C</figcaption>'
             '<table><thead><tr data-id="head"><th data-id="label">L</th><th data-id="value">V</th></tr>'
             '</thead><tbody><tr data-id="row"><td data-id="a">A</td><td data-id="b">n/a</td></tr></tbody></table></figure>'
             '<table><tr data-id="wide"><td data-id="huge" colspan="1000" rowspan="1000">x</td></tr>'
             + ''.join(f'<tr data-id="r{index}"><td data-id="c{index}">x</td></tr>' for index in range(101))
             + '</table>')
    collected = refusal(doc(body), collect=True)
    assert collected.rule == 'forbidden_element'
    assert [item['rule'] for item in collected.violations] == [
        'chart_value', 'table_size', *(['forbidden_element'] * 8),
    ]
