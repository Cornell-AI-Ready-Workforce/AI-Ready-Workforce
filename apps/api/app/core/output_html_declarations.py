"""Per-declaration CSS checks for output_html_v1 (H10, H13).

Each declaration is judged alone, in a fixed order: token-name rules, external
and generating functions, unbounded values and shorthands, then the
css_content, css_hidden_text, css_reorder, css_overlay and color_literal rules.
"""
from __future__ import annotations

import re

from collections.abc import Iterator

from app.core.css_lexer import (
    Token,
)

from app.core.output_html_allowlist import (
    check_allowed,
)

from app.content.output_html_rules import (
    COLOR_FUNCTIONS,
    COLOR_TOKENS,
    ID_PATTERN,
    MIN_CONTRAST,
    NAMED_COLORS,
    THEMES,
    _fail,
)

EXTERNAL_FUNCTIONS = ('url', 'image', 'image-set', 'src', 'expression', 'element')
GENERATING_FUNCTIONS = ('counter', 'counters', 'attr', 'symbols')
BOUNDED = frozenset({
    'display', 'visibility', 'opacity', 'font-size', 'line-height', 'letter-spacing', 'overflow', 'overflow-x',
    'overflow-y', 'overflow-block', 'overflow-inline', 'width', 'height', 'max-width', 'max-height', 'inline-size',
    'block-size', 'max-inline-size', 'max-block-size', 'flex-direction', 'flex-wrap', 'grid-auto-flow', 'float',
    'content', 'list-style', 'list-style-type', 'position', 'margin', 'box-direction', 'outline-offset',
    'outline-width', 'word-spacing', 'border-image-width',
})
# H24: shadow bounds in px (offset, blur, spread); None: no spread length.
SHADOWS = {'box-shadow': (8, 8, 4), 'text-shadow': (2, 2, None)}
# Outline width at most 4px; `thick` is 5px in browsers.
OUTLINE_WIDTHS = {'thin': 1, 'medium': 3}
# Shorthands that set a bounded longhand; `inset` and `list-style` have their own rules.
SHORTHANDS = {'font': 'font-family', 'flex-flow': 'flex-direction', 'grid': None, 'grid-area': None,
              'grid-template': None}
ZERO_SIZE = frozenset({'width', 'height', 'max-width', 'max-height', 'inline-size', 'block-size',
                       'max-inline-size', 'max-block-size'})
WIDE_KEYWORDS = frozenset({'inherit', 'initial', 'unset', 'revert', 'revert-layer'})
# The border-image shorthand can carry border-image-outset (H24).
OVERLAY = frozenset({'top', 'right', 'bottom', 'left', 'z-index', 'clip', 'text-indent', 'translate', 'rotate',
                     'scale', 'filter', 'backdrop-filter', 'mix-blend-mode', 'box-reflect', 'border-image',
                     'border-image-outset'})
REORDER = frozenset({'order', 'box-ordinal-group', 'grid-template-areas', 'direction', 'unicode-bidi',
                     'writing-mode'})
COLOR_PROPERTY = re.compile(
    r'(?:.*-)?color|background(?:-image)?|border(?:-(?:top|right|bottom|left|block|inline)(?:-(?:start|end))?)?'
    r'|outline|box-shadow|text-shadow|text-decoration|column-rule|fill|stroke|text-emphasis|caret')
WEBKIT_TEXT_PAINT = frozenset({'-webkit-text-fill-color', '-webkit-text-stroke', '-webkit-text-stroke-color',
                               '-webkit-text-stroke-width'})
NUMBER = r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)'
# A function call without nested parentheses. A call can only start where a name starts, so the
# lookbehind keeps the scan linear: without it every position inside a long name is retried.
CALL = re.compile(r'(?<![a-z-])[a-z-]+\([^()]*\)')


def words(tokens: list[Token]) -> str:
    """Normalized text: decoded identifiers, source strings, single spaces."""
    parts: list[str] = []
    for token in tokens:
        if token.kind == 'delim' and token.value.isspace():
            if parts and parts[-1] != ' ':
                parts.append(' ')
        else:
            parts.append(token.text if token.kind == 'string' else token.value)
    return ''.join(parts).strip()


def functions(tokens: list[Token]) -> Iterator[tuple[str, int]]:
    """Yield (lowercased name, token index) per function. As in the deck policy,
    whitespace before '(' and escaped '(' inside a name still count as a call."""
    name = None
    for index, token in enumerate(tokens):
        if token.kind == 'ident':
            for part in token.value.lower().split('(')[:-1]:
                yield part, index
            name = token.value.lower(), index
        elif token.kind == 'delim' and token.value == '(' and name:
            yield name
            name = None
        elif not (token.kind == 'delim' and token.value.isspace()):
            name = None


def _unprefixed(name: str) -> str:
    return re.sub(r'\A-(?:webkit|moz|ms|o)-', '', name)


def _fragment_urls(tokens: list[Token], kind: str | None, fragments: dict[str, str]) -> set[int]:
    """Indices of `url(#id)` calls whose id names an SVG element of `kind`."""
    allowed = set()
    for index in range(len(tokens) - 4):
        url, opening, hash_, name, closing = tokens[index:index + 5]
        if (url.kind == 'ident' and url.value.lower() == 'url' and opening.value == '(' and hash_.value == '#'
                and name.kind == 'ident' and closing.value == ')' and opening.kind == hash_.kind == 'delim'
                and closing.kind == 'delim' and ID_PATTERN.fullmatch(name.value)
                and kind is not None and fragments.get(name.value) == kind):
            allowed.update(range(index, index + 5))
    return allowed


def check_functions(tokens: list[Token], *, element_id: str | None = None, detail: str | None = None,
                    allowed: set[int] = frozenset()) -> None:
    calls = list(functions(tokens))
    for name, index in calls:
        if name.endswith(EXTERNAL_FUNCTIONS) and index not in allowed:
            _fail('css_external', element_id, detail)
    for name, _ in calls:
        if name.endswith(GENERATING_FUNCTIONS):
            _fail('css_content', element_id, detail)


def _number(value: str, units: str) -> tuple[float, str] | None:
    match = re.fullmatch(f'({NUMBER})({units})', value)
    return (float(match[1]), match[2]) if match else None


def _line_height_ok(value: str) -> bool:
    if value == 'normal' or value in WIDE_KEYWORDS:
        return True
    parsed = _number(value, r'px|rem|em|%|')
    minimum = {'': 1, 'px': 10, 'rem': 0.625, 'em': 1, '%': 100}
    return parsed is not None and parsed[0] >= minimum[parsed[1]]


def _letter_spacing_ok(value: str) -> bool:
    if value == 'normal' or value in WIDE_KEYWORDS:
        return True
    parsed = _number(value, r'[a-z]+|%|')
    return parsed is not None and (parsed[0] >= 0 or (parsed[1] == 'em' and parsed[0] >= -0.05))


def _length(word: str) -> float | None:
    """A literal px length or a unitless zero; px keeps the bound at any font size."""
    parsed = _number(word, 'px|')
    if parsed is None or (parsed[1] == '' and parsed[0] != 0):
        return None
    return parsed[0]


def _plain_words(value: str) -> list[str] | None:
    """Value words with function calls removed, or None for nested calls."""
    plain = CALL.sub(' ', value)
    return None if '(' in plain else plain.split()


def _outline_ok(value: str) -> bool:
    words = _plain_words(value)
    if words is None:
        return False
    for word in words:
        if word == 'thick':
            return False
        if word not in OUTLINE_WIDTHS and re.match(r'[+-]?[0-9.]', word):
            length = _length(word)
            if length is None or not 0 <= length <= 4:
                return False
    return True


def _shadow_ok(base: str, value: str) -> bool:
    if value == 'none' or value in WIDE_KEYWORDS:
        return True
    offset, blur, spread = SHADOWS[base]
    plain = CALL.sub(' ', value)
    if '(' in plain:
        return False
    for shadow in plain.split(','):
        words = shadow.split()
        lengths = [_length(word) for word in words if re.match(r'[+-]?[0-9.]', word)]
        if None in lengths or not 2 <= len(lengths) <= (3 if spread is None else 4):
            return False
        if 'inset' in words and spread is None:
            return False
        if abs(lengths[0]) > offset or abs(lengths[1]) > offset:
            return False
        if len(lengths) > 2 and not 0 <= lengths[2] <= blur:
            return False
        if len(lengths) > 3 and abs(lengths[3]) > spread:
            return False
    return True


def _vertical_margins(base: str, words: list[str]) -> list[str]:
    """The top and bottom values of a margin declaration (shorthand order: top, right, bottom, left)."""
    if base in ('margin-top', 'margin-bottom', 'margin-block', 'margin-block-start', 'margin-block-end'):
        return words
    if base == 'margin' and 1 <= len(words) <= 4:
        return [words[0]] if len(words) < 3 else [words[0], words[2]]
    return []


def _var_arguments(value: list[Token]) -> list[str | None]:
    """The first argument of each var() call, or None when it is not an identifier."""
    arguments = []
    for index, token in enumerate(value):
        if token.kind == 'ident' and token.value.lower() == 'var':
            # Scan in place: the skipped runs between var() calls are disjoint, so the whole loop is linear.
            after = index + 1
            while after < len(value) and value[after].kind == 'delim' and (
                    value[after].value.isspace() or value[after].value == '('):
                after += 1
            argument = value[after] if after < len(value) else None
            arguments.append(argument.value if argument is not None and argument.kind == 'ident' else None)
    return arguments


def _color_hint(name: str) -> str:
    if name == 'color':
        return 'var(--doc-fg)'
    if name.startswith('background'):
        return 'var(--doc-surface)'
    if name in ('fill', 'stroke', 'stop-color'):
        return 'var(--chart-1)'
    if name.startswith(('border', 'outline', 'column-rule', 'text-decoration')):
        return 'var(--doc-rule)'
    return 'var(--doc-accent)'


def check_declaration(name: str, value: list[Token], *, kinds: frozenset[str], fragments: dict[str, str],
                      notes: bool = False, element_id: str | None = None) -> None:
    """``kinds``: the subject kinds the declaration applies to (output_html_allowlist).
    The refusal checks below name specific rules; the allowlist then closes the set.
    `content` belongs to ::before and ::after, since `content:none` on an element would
    hide its children. transform and opacity belong to shapes inside svg (H24)."""
    svg = bool(kinds) and kinds <= {'svg', 'shape'}
    shape = kinds == {'shape'}
    pseudo = kinds == {'pseudo'}
    prop = name.lower()
    base = _unprefixed(prop)
    text = words(value)
    low = text.lower()
    kind = {'fill': 'paint', 'stroke': 'paint', 'clip-path': 'clip'}.get(base) if svg else None
    fragment = _fragment_urls(value, kind, fragments)
    call_list = list(functions(value))
    calls = [call for call, _ in call_list]
    # Function names and fragment ids are not keywords: `url(#red)` names no colour.
    skip = fragment | {index for _, index in call_list}
    terms = [token.value.lower() for index, token in enumerate(value) if token.kind == 'ident' and index not in skip]
    detail = f'{name}:{text}'

    def fail(rule: str, hint: str | None = None):
        _fail(rule, element_id, detail, hint)

    if prop.startswith(('--doc-', '--chart-')):
        fail('color_literal')
    check_functions(value, element_id=element_id, detail=detail, allowed=fragment)
    if base in SHADOWS or base == 'outline':
        # Shadows and outlines take literal lengths; var() may name only a colour token.
        if (any(call not in COLOR_FUNCTIONS | {'var'} for call in calls)
                or any(argument not in COLOR_TOKENS for argument in _var_arguments(value))):
            fail('css_unbounded')
    elif base in BOUNDED or base.startswith('margin'):
        if calls:
            fail('css_unbounded')
    if base in SHORTHANDS:
        fail('css_unbounded', SHORTHANDS[base])
    # css_content
    if base == 'content' and not (pseudo and (low == 'none' or (len(value) == 1 and value[0].kind == 'string'
                                                                and value[0].value == ''))):
        fail('css_content', '""')
    if base in ('list-style', 'list-style-type') and any(token.kind == 'string' for token in value):
        fail('css_content')
    if base in ('counter-reset', 'counter-increment', 'counter-set'):
        fail('css_content')
    if base in ('text-emphasis', 'text-emphasis-style') and (
            any(token.kind == 'string' for token in value) or 'var' in calls):
        fail('css_content')
    if base == 'hyphenate-character' and low != 'auto':
        fail('css_content', 'auto')
    # css_hidden_text
    if base == 'text-transform' and low not in ('none', 'uppercase'):
        fail('css_hidden_text', 'none')
    if base == 'visibility' and low != 'visible':
        fail('css_hidden_text', 'visible')
    if base in ('content-visibility', 'text-overflow', 'line-clamp', 'zoom', 'font-size-adjust', 'text-security',
                'tab-size'):
        fail('css_hidden_text')
    if base == 'opacity':
        parsed = _number(low, '%|')
        if not shape or parsed is None or parsed[0] / (100 if parsed[1] else 1) < 0.4:
            fail('css_hidden_text', '0.4' if shape else None)
    if base == 'font-size':
        parsed = _number(low, 'px|rem')
        if parsed is None or parsed[0] < (10 if parsed[1] == 'px' else 0.625):
            fail('css_hidden_text', '10px')
    if base == 'line-height' and not _line_height_ok(low):
        fail('css_hidden_text', '1')
    if base in ('letter-spacing', 'word-spacing') and not _letter_spacing_ok(low):
        fail('css_hidden_text', '-0.05em')
    if base.startswith('overflow') and {'hidden', 'clip'} & set(terms):
        fail('css_hidden_text', 'auto')
    if base in ZERO_SIZE and re.fullmatch(r'[+-]?(?:0+(?:\.0*)?|\.0+)(?:[a-z]+|%)?', low):
        fail('css_hidden_text')
    if base == 'color' and low == 'transparent':
        fail('css_hidden_text', 'var(--doc-fg)')
    # css_reorder
    if not pseudo and 'auto' in _vertical_margins(base, low.split()):
        # A vertical auto margin can push one item of a flex row below the next one.
        fail('css_reorder', '0')
    if base in REORDER or base.startswith(('grid-row', 'grid-column')):
        fail('css_reorder')
    if base == 'flex-direction' and '-reverse' in low:
        fail('css_reorder', low.replace('-reverse', ''))
    if base == 'box-direction' and 'reverse' in terms:
        fail('css_reorder')
    if base == 'flex-wrap' and 'wrap-reverse' in terms:
        fail('css_reorder', 'wrap')
    if base == 'grid-auto-flow' and 'dense' in terms:
        fail('css_reorder', 'row')
    if base == 'float' and not svg:
        # An inline float can move a word ahead of earlier text.
        fail('css_reorder')
    # css_overlay
    if base == 'position' and low != 'static':
        fail('css_overlay', 'static')
    if base in OVERLAY or base.startswith(('inset', 'mask', 'offset')) or (
            base == 'transform' and not shape):
        fail('css_overlay')
    if base in SHADOWS and not _shadow_ok(base, low):
        fail('css_overlay', '0 2px 8px var(--doc-rule)' if base == 'box-shadow' else '0 1px 2px var(--doc-rule)')
    if base == 'outline-offset' and not 0 <= (_length(low) if _length(low) is not None else -1) <= 4:
        fail('css_overlay', '2px')
    if base in ('outline', 'outline-width') and not _outline_ok(low):
        fail('css_overlay', '2px')
    if base == 'border-image-width' and any(re.fullmatch(f'{NUMBER}[a-z]+', word) and _length(word) is None
                                            for word in low.split()):
        fail('css_overlay', '1px')
    if base == 'clip-path' and len(fragment) != len(value):
        fail('css_overlay')
    if base.startswith('margin') and re.search(r'(?:\A|[\s,(])-\.?[0-9]', low):
        fail('css_overlay', '0')
    # color_literal
    if prop in WEBKIT_TEXT_PAINT:
        fail('color_literal')
    hint = _color_hint(base)
    hexes = [index for index, token in enumerate(value) if token.kind == 'delim' and token.value == '#']
    if any(index not in fragment for index in hexes) or COLOR_FUNCTIONS.intersection(calls):
        fail('color_literal', hint)
    if prop.startswith('--') or COLOR_PROPERTY.fullmatch(base) or any(call.endswith('gradient') for call in calls):
        named = [term for term in terms if term in NAMED_COLORS
                 or (term.startswith(('-webkit-', '-moz-')) and not prop.startswith('--'))]
        if named:
            fail('color_literal', hint)
        if not prop.startswith('--'):
            if WIDE_KEYWORDS.intersection(terms) - {'inherit'}:
                fail('color_literal', hint)
            if any(argument not in COLOR_TOKENS for argument in _var_arguments(value)):
                fail('color_literal', hint)
    if base.startswith('background') and 'currentcolor' in terms:
        # A background equal to the text colour hides the element's own text.
        fail('css_same_color', hint)
    check_allowed(name, low, calls, kinds, notes=notes, element_id=element_id, detail=detail)


def _token(value: list[Token]) -> str | None:
    """The token a color value resolves to: the first var() argument. Every token is defined, so a
    fallback never applies."""
    arguments = _var_arguments(value)
    return arguments[0] if arguments else None


def _luminance(color: str) -> float:
    channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4 for channel in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(first: str, second: str) -> float:
    darker, lighter = sorted((_luminance(first), _luminance(second)))
    return (lighter + 0.05) / (darker + 0.05)


# Text and background token pairs below MIN_CONTRAST in the light or the dark theme; a token on
# itself is the 1:1 case.
LOW_CONTRAST = frozenset(
    (text, background) for text in COLOR_TOKENS for background in COLOR_TOKENS
    if any(_contrast(theme[text], theme[background]) < MIN_CONTRAST for theme in THEMES.values()))


def check_same_color(declarations: list[tuple[str, list[Token]]], element_id: str | None = None) -> None:
    """One block may not set a text token and a background token that are hard to read
    together in either theme (LOW_CONTRAST)."""
    colors = {_token(value) for name, value in declarations if name.lower() == 'color'} - {None}
    for name, value in declarations:
        if name.lower() in ('background', 'background-color'):
            used = {token.value for token in value if token.kind == 'ident' and token.value in COLOR_TOKENS}
            if any((color, background) in LOW_CONTRAST for color in colors for background in used):
                _fail('css_same_color', element_id, f'{name}:{words(value)}')
