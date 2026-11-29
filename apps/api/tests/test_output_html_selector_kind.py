"""Selector subject kinds: only a positive :is()/:where() group on the subject proves a kind.

apps/app/__tests__/lib/output-html-selector-kind.test.ts holds the same cases, the
same grammar and the same seeds for the browser mirror.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from app.content.output_html_rules import OutputHTMLValidationError
from app.core.output_html import canonicalize_output

from output_html_helpers import doc


def _rule(style: str) -> str | None:
    try:
        canonicalize_output(doc('<p data-id="p1">x</p>', style))
    except OutputHTMLValidationError as error:
        return error.rule
    return None


TRANSFORM = 'transform:rotate(1deg)'


@pytest.mark.parametrize(('control', 'selector', 'declaration'), [
    ('[data-id]', ':not(:is(rect))', TRANSFORM),
    ('p', ':not(:is(rect))', 'opacity:.5'),
    ('p', ':not(:is(div))', 'display:flex'),
])
def test_is_inside_not_takes_the_control_refusal(control, selector, declaration):
    expected = _rule(f'{control}{{{declaration}}}')
    assert expected is not None
    assert _rule(f'{selector}{{{declaration}}}') == expected


@pytest.mark.parametrize('selector', [
    ':not(:where(rect))',
    '[data-id]:not(:is(rect))',
    'p:not(:is(rect))',
    ':not(:is(rect), .x)',
    ':not(:not(:is(rect)))',
    ':is(:not(:is(rect)))',
    ':has(:is(rect))',
    ':nth-child(1 of :is(rect))',
    '[data-x=:is(rect)]',
])
def test_groups_off_the_subject_prove_no_kind(selector):
    assert _rule(f'{selector}{{{TRANSFORM}}}') == 'css_overlay'


@pytest.mark.parametrize('selector', [
    ':is(rect)',
    'rect:is(.a, .b)',
    ':is(rect):not(.x)',
    ':is(rect):not(:is(p))',
    ':not(:is(p)):is(rect)',
    ':where(rect, rect.a)',
    ':is(rect):has(.a)',
])
def test_groups_on_the_subject_still_prove_their_kind(selector):
    assert _rule(f'{selector}{{{TRANSFORM}}}') is None


def _random(seed: int) -> Callable[[], float]:
    """mulberry32, as in the browser test, so both languages build the same selectors."""
    state = seed

    def imul(left: int, right: int) -> int:
        return (left * right) & 0xffffffff

    def next_value() -> float:
        nonlocal state
        state = (state + 0x6d2b79f5) & 0xffffffff
        mixed = imul(state ^ (state >> 15), 1 | state)
        mixed = ((mixed + imul(mixed ^ (mixed >> 7), 61 | mixed)) & 0xffffffff) ^ mixed
        return (mixed ^ (mixed >> 14)) / 4294967296

    return next_value


TYPES = ['', '', 'p', 'div', 'rect', 'circle']
GROUPS = ['is', 'where', 'not']
SEEDS = [1, 2, 3, 5, 8]
PER_SEED = 60


def _selector_list(next_value: Callable[[], float], depth: int) -> str:
    """One or two compound selectors: a type, then up to two of a class, an attribute
    or (to depth 3) a nested :is()/:where()/:not() group."""
    selectors = []
    for _ in range(1 + int(next_value() * 2)):
        parts = [TYPES[int(next_value() * len(TYPES))]]
        for _ in range(int(next_value() * 3)):
            choice = int(next_value() * (5 if depth < 3 else 2))
            if choice == 0:
                parts.append('.a')
            elif choice == 1:
                parts.append('[data-id]')
            else:
                parts.append(f':{GROUPS[choice - 2]}({_selector_list(next_value, depth + 1)})')
        selectors.append(''.join(parts) or '.a')
    return ', '.join(selectors)


FIRST_SELECTORS = [':not(:where(circle.a), [data-id]), .a', 'rect', ':is(.a, div:where(rect[data-id]))']


def test_the_grammar_matches_the_browser_test():
    next_value = _random(SEEDS[0])
    assert [_selector_list(next_value, 1) for _ in range(3)] == FIRST_SELECTORS


def test_not_is_of_any_selector_list_never_proves_a_shape():
    shapes = 0
    for seed in SEEDS:
        next_value = _random(seed)
        for _ in range(PER_SEED):
            selectors = _selector_list(next_value, 1)
            shapes += _rule(f':is({selectors}){{{TRANSFORM}}}') is None
            assert _rule(f':not(:is({selectors})){{{TRANSFORM}}}') == 'css_overlay', (seed, selectors)
    # The grammar reaches shape kinds, so the wrapped check is not vacuous.
    assert shapes > 0
