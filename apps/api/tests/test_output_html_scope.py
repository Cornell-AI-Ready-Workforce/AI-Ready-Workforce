"""Direct tests for the element-scope check and the tree-returning canonicalizer."""

import pytest

from app.content.output_html_rules import OutputHTMLValidationError
from app.core.output_html import canonicalize_output, canonicalize_output_tree, parse_output, serialize_output
from app.core.output_html_scope import enforce_element_scope


def doc(body: str) -> str:
    return ('<!DOCTYPE html><html lang="en" data-doc-version="1" data-profile="document"><head>'
            f'<meta charset="utf-8"><title>T</title></head><body><main data-doc>{body}</main></body></html>')


BEFORE = doc('<h1 data-id="h1">Title</h1><p data-id="p1">One</p><p data-id="p2">Two</p>')


def scope_refusal(after: str, element_ids: set[str]) -> dict:
    with pytest.raises(OutputHTMLValidationError) as caught:
        enforce_element_scope(BEFORE, after, element_ids)
    return caught.value.diagnostic()


def test_bound_element_text_and_style_may_change():
    after = BEFORE.replace('<p data-id="p1">One</p>',
                           '<p data-id="p1" style="color:var(--doc-accent)">One, <em>edited</em></p>')
    enforce_element_scope(BEFORE, after, {'p1'})


def test_change_outside_the_bound_elements_is_refused():
    after = BEFORE.replace('>Two<', '>Changed<')
    assert scope_refusal(after, {'p1'})['rule'] == 'element_scope'


@pytest.mark.parametrize('element_id', ['missing', 'r1'])
def test_unknown_or_non_text_ids_are_refused_by_name(element_id):
    before = doc('<table><tbody><tr data-id="r1"><td data-id="c1">x</td></tr></tbody></table>')
    with pytest.raises(OutputHTMLValidationError) as caught:
        enforce_element_scope(before, before, {element_id})
    assert caught.value.diagnostic()['rule'] == 'element_scope'
    assert caught.value.diagnostic()['element_id'] == element_id


def test_invalid_after_document_is_refused_by_the_validator():
    after = BEFORE.replace('>One<', ' style="color:#000">One<')
    assert scope_refusal(after, {'p1'})['rule'] == 'color_literal'


def test_canonicalize_output_tree_returns_the_validated_tree_and_canonical_bytes():
    source = doc('<p data-id="p1">One</p>')
    root, canonical = canonicalize_output_tree(source)
    assert canonical == canonicalize_output(source)
    assert serialize_output(root) == serialize_output(parse_output(source, size_guard=False)) == canonical


def test_canonicalize_output_tree_refuses_an_invalid_document():
    with pytest.raises(OutputHTMLValidationError) as caught:
        canonicalize_output_tree(doc('<p data-id="p1" style="color:#000">One</p>'))
    assert caught.value.diagnostic()['rule'] == 'color_literal'
