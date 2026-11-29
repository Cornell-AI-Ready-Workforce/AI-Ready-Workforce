"""The output_html_v1 CSS allowlist (H26): properties and values per subject kind.

Each declaration applies to subject kinds: the element kind of a style attribute's
element, or of each selector's last compound. A declaration passes only when every
kind allows the property and its value. A refusal names the most specific rule, else
css_declaration. The refusal checks in output_html_declarations run first.
"""
from __future__ import annotations

import re

from typing import Callable, NamedTuple

from app.content.output_html_rules import (
    RULES,
    SVG_TAGS,
    _fail,
)

NUMBER = r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)'
LENGTH_UNITS = 'px|em|rem|%|ch|ex|vw|vh|vmin|vmax'
_CSS = RULES['css']
KINDS_BY_TAG = {tag: kind for kind, tags in _CSS['tag_kinds'].items() for tag in tags}
_KIND_GROUPS = {name: frozenset(kinds) for name, kinds in _CSS['kind_groups'].items()}
DISPLAYS = {kind: frozenset(values) for kind, values in _CSS['displays'].items()}
KNOWN_DISPLAYS = frozenset().union(*DISPLAYS.values(), _CSS['other_displays'])
# Placement and self-alignment move items out of document order.
REORDERING = frozenset(_CSS['reordering'])
HIDING = frozenset(_CSS['hiding'])
_NAME_CHARS = frozenset('abcdefghijklmnopqrstuvwxyz-')
ALIGN = r'(?:(?:safe|unsafe) )?(?:start|end|center|flex-start|flex-end|left|right)'


class Value(NamedTuple):
    low: str  # normalized, lowercased value text
    words: list[str]  # words outside function calls, split at spaces, commas and slashes
    calls: list[str]


def _outside(low: str) -> str | None:
    """Replace each function call or parenthesized group, with its [a-z-] name, by one space.

    One pass with a stack, so nesting depth costs nothing extra. An unmatched ')' returns
    None; an unmatched '(' stays in the text.
    """
    out: list[str] = []
    opens: list[int] = []
    for char in low:
        if char == '(':
            start = len(out)
            while start and out[start - 1] in _NAME_CHARS:
                start -= 1
            opens.append(start)
            out.append(char)
        elif char == ')':
            if not opens:
                return None
            del out[opens.pop():]
            out.append(' ')
        else:
            out.append(char)
    return ''.join(out)


def _length(word: str, units: str = LENGTH_UNITS, negative: bool = False) -> bool:
    match = re.fullmatch(f'({NUMBER})({units})', word)
    return word == '0' or (match is not None and (negative or float(match[1]) >= 0))


def _px_at_most(word: str, limit: float) -> bool:
    match = re.fullmatch(f'({NUMBER})(px)', word)
    return word == '0' or (match is not None and 0 <= float(match[1]) <= limit)


def _all(*allowed: str, lengths: bool = False, count: int = 4) -> Callable[[Value], bool]:
    return lambda value: 0 < len(value.words) <= count and all(
        word in allowed or (lengths and _length(word)) for word in value.words)


def _one(*allowed: str) -> Callable[[Value], bool]:
    return lambda value: value.low in allowed


def _anything(value: Value) -> bool:
    return True


def _number(value: Value) -> bool:
    return len(value.words) == 1 and re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', value.words[0]) is not None


def _weight(value: Value) -> bool:
    return value.low in ('normal', 'bold', 'bolder', 'lighter') or (
        re.fullmatch(r'[0-9]{1,4}', value.low) is not None and 1 <= int(value.low) <= 1000)


def _decoration_thickness(word: str) -> bool:
    return word in ('auto', 'from-font') or _px_at_most(word, 4)


def _tracks(value: Value) -> bool:
    """Track sizes only: no named lines, no areas, no subgrid."""
    if '[' in value.low or '"' in value.low or "'" in value.low:
        return False
    words = [word for word in re.split(r'[\s,()]+', value.low) if word]
    return all(word in ('auto', 'min-content', 'max-content', 'auto-fill', 'auto-fit', 'minmax', 'repeat',
                        'fit-content') or _length(word, LENGTH_UNITS + '|fr')
               or re.fullmatch(r'[0-9]+', word) for word in words)


def _flex(value: Value) -> bool:
    if value.low in ('none', 'auto', 'initial'):
        return True
    return 0 < len(value.words) <= 3 and all(
        re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', word) or _length(word) or word in ('auto', 'content')
        for word in value.words)


def _color(value: Value) -> bool:
    """A var() token (checked by color_literal) or one colour keyword."""
    return len(value.words) <= 1 and all(word in ('currentcolor', 'inherit', 'transparent') for word in value.words) \
        and bool(value.words or value.calls)


def _keywords_only(*allowed: str) -> Callable[[Value], bool]:
    return lambda value: all(word in allowed for word in value.words)


def _align(*allowed: str) -> Callable[[Value], bool]:
    """Container alignment moves items together and keeps their order in a row. A vertical
    offset between items of one row (end or center with unequal heights) is not treated as
    reordering; per-item offsets (self-alignment, vertical auto margins) are refused."""
    pattern = re.compile('|'.join([*allowed, ALIGN]))
    return lambda value: pattern.fullmatch(value.low) is not None


def _border(*allowed: str) -> Callable[[Value], bool]:
    return lambda value: 0 < len(value.words) <= 3 and all(
        word in allowed or _length(word) for word in value.words) or (not value.words and value.calls == ['var'])


# Named value checks for the JSON property table; each factory takes the entry's args.
CHECKS: dict[str, Callable[..., Callable[[Value], bool]]] = {
    'anything': lambda: _anything,
    'one': lambda values: _one(*values),
    'all': lambda values, lengths=False, count=4: _all(*values, lengths=lengths, count=count),
    'keywords_only': lambda values: _keywords_only(*values),
    'first_word': lambda values: lambda value: value.words[:1] in [[word] for word in values],
    'number': lambda: _number,
    'weight': lambda: _weight,
    'color': lambda: _color,
    'tracks': lambda: _tracks,
    'flex': lambda: _flex,
    'align': lambda values: _align(*values),
    'border': lambda values: _border(*values),
    'text_decoration': lambda values: lambda value: all(
        word in values or _decoration_thickness(word) for word in value.words),
    'decoration_thickness': lambda: lambda value: _decoration_thickness(value.low),
    # Template additions: slides need aspect-ratio (contract).
    'aspect_ratio': lambda: lambda value: value.low == 'auto' or re.fullmatch(
        r'[0-9]+(?:\.[0-9]+)?(?: ?/ ?[0-9]+(?:\.[0-9]+)?)?', value.low) is not None,
    'number_or_length': lambda: lambda value: _number(value) or _all(lengths=True, count=1)(value),
    'dasharray': lambda: lambda value: value.low == 'none' or all(
        _length(word) or re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', word) for word in value.words),
}


def _kinds(names: list[str]) -> frozenset[str]:
    return frozenset().union(*(_KIND_GROUPS[name[1:]] if name.startswith('@') else {name} for name in names))


# Property: (kinds, allowed functions, value check). Bounds in output_html_declarations already ran.
PROPERTIES: dict[str, tuple[frozenset[str], frozenset[str], Callable[[Value], bool]]] = {
    name: (_kinds(entry['kinds']), frozenset(entry.get('functions', ())), CHECKS[entry['check']](**entry.get('args', {})))
    for name, entry in _CSS['properties'].items()
}
FAMILIES = (
    (re.compile(r'margin-(?:top|right|bottom|left|block|inline)(?:-start|-end)?'), 'margin'),
    (re.compile(r'padding-(?:top|right|bottom|left|block|inline)(?:-start|-end)?'), 'padding'),
    (re.compile(r'border(?:-(?:top|right|bottom|left|block|inline)(?:-start|-end)?)?'), 'border'),
    (re.compile(r'border(?:-(?:top|right|bottom|left|block|inline)(?:-start|-end)?)?-width'), 'border-width'),
    (re.compile(r'border(?:-(?:top|right|bottom|left|block|inline)(?:-start|-end)?)?-style'), 'border-style'),
    (re.compile(r'border(?:-(?:top|right|bottom|left|block|inline)(?:-start|-end)?)?-color'), 'border-color'),
    (re.compile(r'border-(?:top|bottom|start|end)-(?:left|right|start|end)-radius'), 'border-radius'),
)


def element_kind(tag: str, in_svg: bool) -> str:
    if in_svg or tag == 'svg':
        return 'svg' if tag == 'svg' else 'shape'
    return KINDS_BY_TAG.get(tag, 'any')


def selector_kind(compound_tag: str | None, pseudo: str | None) -> str:
    if pseudo is not None:
        return {'before': 'pseudo', 'after': 'pseudo', 'marker': 'marker'}.get(pseudo, 'other')
    if compound_tag is None:
        return 'any'
    return KINDS_BY_TAG.get(compound_tag, 'shape' if compound_tag in SVG_TAGS else 'any')


def _display_rule(low: str, kind: str) -> str:
    if kind == 'head':
        return 'css_content'
    if low in ('none', 'contents', 'table-column', 'table-column-group'):
        return 'css_hidden_text'
    if 'list-item' in low.split():
        return 'css_content'
    return 'css_reorder' if low in KNOWN_DISPLAYS or low.startswith('ruby') else 'css_hidden_text'


def check_allowed(name: str, low: str, calls: list[str], kinds: frozenset[str], *, notes: bool,
                  element_id: str | None, detail: str) -> None:
    base = name.lower()
    entry = PROPERTIES.get(base) or next((PROPERTIES[family] for pattern, family in FAMILIES
                                         if pattern.fullmatch(base)), None)
    outside = _outside(low)
    value = Value(low, [word for word in re.split(r'[\s,/]+', outside or '') if word], calls)
    for kind in sorted(kinds):
        if base == 'display':
            if low in DISPLAYS.get(kind, ()) or (notes and low == 'none'):
                continue
            _fail(_display_rule(low, kind), element_id, detail, ', '.join(sorted(DISPLAYS.get(kind, ()))) or None)
        if entry is None or kind not in entry[0]:
            rule = ('css_reorder' if base in REORDERING else 'css_hidden_text' if base in HIDING
                    else 'css_overlay' if base == 'vertical-align' else 'css_declaration')
            _fail(rule, element_id, detail)
        if kind == 'pseudo' and base in ('width', 'height') and not _px_at_most(low, 48):
            _fail('css_overlay', element_id, detail, '48px')
        if not set(calls) <= entry[1]:
            _fail('css_unbounded', element_id, detail)
        if outside is None or not entry[2](value):
            thickness = base.startswith('text-decoration') and any(
                _length(word, 'px') and not _decoration_thickness(word) for word in value.words)
            _fail('css_overlay' if thickness else 'css_declaration', element_id, detail)
