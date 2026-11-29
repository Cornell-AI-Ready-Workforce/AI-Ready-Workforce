from __future__ import annotations

from functools import lru_cache

from pathlib import Path

import re

from app.core.css_lexer import (
    CSSLexError,
    tokenize,
)

from app.content.deck_html_rules import (
    TOKEN_PATTERN,
    FONT_PROPERTIES,
    FONT_TOKEN_PREFIXES,
    DeckHTMLValidationError,
    _fail,
)


def _css_scan(css: str, *, allow_empty_content: bool = False) -> tuple[str, str]:
    """Tokenize once; preserve offsets for declaration parsing, never rewrite CSS."""
    if '<' in css:
        _fail('unsafe_css')
    try:
        tokens = tokenize(css)
    except CSSLexError:
        _fail('unsafe_css')
    clean, mask = [], []
    name = marker = ''
    text_rule = None
    functions = ('url', 'image-set', '-webkit-image-set', 'expression', 'src', 'image')
    for token in tokens:
        start, index = token.start, token.end
        if token.kind == 'comment':
            clean.append(token.text)
            mask.append(token.text)
            continue
        if token.kind == 'string':
            clean.append(token.text)
            mask.append(' ' * (index - start))
            name = marker = ''
            continue
        if token.kind == 'ident':
            name = token.value.lower()
            if name == 'content' and text_rule is None:
                if not (allow_empty_content and css[start:index] == 'content'
                        and re.match(r'''\s*:\s*(?:""|'')\s*(?=[;}])''', css[index:])):
                    text_rule = 'css_content'
            if name in {'counter-reset', 'counter-increment', 'counter-set'} and text_rule is None:
                text_rule = 'css_counter'
            if ('<' in name or any(part.endswith(functions) for part in name.split('(')[:-1])
                    or name in {'@import', '!important'}
                    or (marker, name) in {('@', 'import'), ('!', 'important')}):
                _fail('unsafe_css')
            marker = ''
            clean.append(token.text)
            # Escaped punctuation belongs to the identifier, not the CSS grammar.
            mask.append('x' * (index - start))
            continue
        char = token.value
        if char == '(':
            if name in {'counter', 'counters'} and text_rule is None:
                text_rule = 'css_counter'
            if name == 'attr' and text_rule is None:
                text_rule = 'css_attr'
            if name.endswith(functions):
                _fail('unsafe_css')
        if not char.isspace():
            marker = char if char in '@!' else ''
            name = ''
        clean.append(char)
        mask.append(char)
    if text_rule:
        _fail(text_rule)
    return ''.join(clean), ''.join(mask)


def _declarations(css: str, mask: str | None = None) -> list[tuple[str, str]]:
    if mask is None:
        css, mask = _css_scan(css)
    declarations = []
    start = depth = 0
    for index, char in enumerate(mask + ';'):
        if char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
        elif char == ';' and depth == 0:
            part = css[start:index].strip()
            if part:
                name, separator, value = part.partition(':')
                if not separator or not name.strip() or not value.strip():
                    _fail('css_declaration')
                declarations.append((name.strip(), value.strip()))
            start = index + 1
    if depth != 0:
        _fail('css_declaration')
    return declarations


def _css_rules(css: str, mask: str):
    start = depth = 0
    selector = ''
    body_start = 0
    for index, char in enumerate(mask):
        if char == '{':
            if depth == 0:
                selector = css[start:index].strip()
                body_start = index + 1
            depth += 1
        elif char == '}':
            depth -= 1
            if depth == 0:
                yield selector, css[body_start:index], mask[body_start:index]
                start = index + 1
        elif char == ';' and depth == 0:
            _fail('stylesheet_template')
        if depth < 0:
            _fail('css_declaration')
    if depth:
        _fail('css_declaration')
    if css[start:].strip():
        _fail('stylesheet_template')


def _literal_color(value: str) -> str | None:
    value = value.lower().strip()
    if re.fullmatch(r'#[0-9a-f]{3}', value):
        return '#' + ''.join(char * 2 for char in value[1:])
    if re.fullmatch(r'#[0-9a-f]{6}', value):
        return value
    rgb = re.fullmatch(r'rgb\(\s*(\d{1,3})\s*[, ]\s*(\d{1,3})\s*[, ]\s*(\d{1,3})\s*\)', value)
    if rgb and all(int(channel) <= 255 for channel in rgb.groups()):
        return '#' + ''.join(f'{int(channel):02x}' for channel in rgb.groups())
    return {'white': '#ffffff', 'black': '#000000', 'red': '#ff0000', 'blue': '#0000ff'}.get(value)


def _check_text_css(declarations: list[tuple[str, str]], *, notes: bool = False,
                    element_id: str | None = None) -> None:
    values = {name.lower(): value.lower() for name, value in declarations}
    for name, value in declarations:
        name, value = name.lower(), value.lower()
        rule = None
        if name == 'display' and value == 'none' and not notes:
            rule = 'css_display_none'
        elif name == 'visibility' and value in {'hidden', 'collapse'}:
            rule = 'css_visibility_hidden'
        elif name in {'font-size', 'width', 'height', 'max-width', 'max-height'} and re.fullmatch(
            r'[+-]?(?:0+(?:\.0*)?|\.0+)(?:[a-z]+|%)?', value,
        ):
            rule = 'css_font_size_zero' if name == 'font-size' else 'css_zero_size'
        elif name in {'left', 'right', 'top', 'bottom', 'inset', 'text-indent', 'transform', 'translate'}:
            rule = 'css_off_canvas'
        if rule:
            _fail(rule, element_id)
    raw_foreground = values.get('color', '')
    raw_background = values.get('background-color', values.get('background', ''))
    foreground = _literal_color(raw_foreground)
    background = _literal_color(raw_background)
    equal_literal = (raw_foreground == raw_background
                     and re.fullmatch(r'(?:[a-z]+|(?:rgb|hsl)a?\([\d.,%+ /-]+\))', raw_foreground)
                     and raw_foreground not in {'inherit', 'initial', 'unset', 'revert', 'currentcolor'})
    if (foreground is not None and foreground == background) or equal_literal:
        _fail('css_same_color', element_id)


@lru_cache(maxsize=1)
def _template_rules() -> list[tuple[str, list[tuple[str, str]]]]:
    template = (Path(__file__).parents[1] / 'resources/deck_template.html').read_text()
    css, mask = _css_scan(template.split('<style>', 1)[1].split('</style>', 1)[0], allow_empty_content=True)
    return [(selector, _declarations(body, body_mask)) for selector, body, body_mask in _css_rules(css, mask)]


def _stylesheet(root) -> set[str]:
    styles = list(root.iter('style'))
    if len(styles) != 1:
        _fail('style_count')
    css, mask = _css_scan(styles[0].text or '', allow_empty_content=True)
    expected = _template_rules()
    rules = [(selector, _declarations(body, body_mask)) for selector, body, body_mask in _css_rules(css, mask)]
    for selector, declarations in rules:
        if '::' in selector and (selector, declarations) in expected:
            # Only the exact frozen decorative rules may create empty boxes.
            continue
        if any(name == 'content' for name, _ in declarations):
            _fail('css_content')
        _check_text_css(declarations, notes=selector == 'aside[data-notes]')
    tokens = set()
    aspect_ratio = hidden_notes = False
    for selector, body, body_mask in _css_rules(css, mask):
        selectors = {value.strip() for value in selector.split(',')}
        relevant = selectors & {':root', 'section[data-slide]', 'aside[data-notes]'}
        if not relevant:
            continue
        required_declarations = dict(_declarations(body, body_mask))
        if ':root' in selectors:
            for name in required_declarations:
                if name.startswith('--'):
                    if not TOKEN_PATTERN.fullmatch(name):
                        _fail('root_tokens')
                    tokens.add(name)
        if 'section[data-slide]' in selectors and 'aspect-ratio' in required_declarations:
            aspect_ratio = bool(re.fullmatch(r'16\s*/\s*9', required_declarations['aspect-ratio'], re.I))
        if 'aside[data-notes]' in selectors and 'display' in required_declarations:
            hidden_notes = required_declarations['display'].lower() == 'none'
    if not tokens:
        _fail('root_tokens')
    if not aspect_ratio:
        _fail('slide_aspect_ratio')
    if not hidden_notes:
        _fail('notes_visibility')
    if len(rules) != len(expected):
        _fail('stylesheet_template')
    for (selector, declarations), (template_selector, template_declarations) in zip(rules, expected, strict=True):
        if selector != template_selector or len(declarations) != len(template_declarations):
            _fail('stylesheet_template')
        for (name, value), (template_name, template_value) in zip(declarations, template_declarations, strict=True):
            if name != template_name:
                _fail('stylesheet_template')
            if selector == ':root' and name == '--deck-accent':
                # The editable accent uses hex only; literal comparisons below
                # still recognize other colour syntax in refused declarations.
                if not re.fullmatch(r'#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?', value):
                    _fail('color_token')
                color = _literal_color(value)
                if color is None:
                    _fail('color_token')
                channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
                linear = [channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
                          for channel in channels]
                luminance = sum(channel * weight for channel, weight in zip(linear, (0.2126, 0.7152, 0.0722), strict=True))
                if 1.05 / (luminance + 0.05) < 4.5:
                    _fail('css_same_color')
            elif value != template_value:
                _fail('stylesheet_template')
    return tokens


def _font_style(node, tokens: set[str]) -> dict[str, str]:
    element_id = node.get('data-id')
    try:
        declarations = _declarations(node.get('style', ''))
    except DeckHTMLValidationError as exc:
        if exc.rule in {'css_content', 'css_counter', 'css_attr'}:
            _fail(exc.rule, element_id)
        _fail('font_style', element_id)
    _check_text_css(declarations, element_id=element_id)
    for name, value in declarations:
        match = re.fullmatch(r'var\(\s*(--deck-[\w-]+)\s*\)', value)
        if name not in FONT_PROPERTIES.values() or not match:
            _fail('font_style', element_id)
        if match[1] not in tokens:
            _fail('undeclared_token', element_id)
        if not match[1].startswith(FONT_TOKEN_PREFIXES[name]):
            _fail('font_style', element_id)
    return dict(declarations)
