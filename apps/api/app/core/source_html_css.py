"""Minimal CSS scan for source_html_v1: url() targets and literal colours.

Interim code: move this scanner onto the shared CSS lexical layer
(architecture/output-html-v1.md § Styles) when that layer lands.

The tokenizer follows CSS Syntax 3 closely enough to find every url, string
argument, hash, identifier and function name: it preprocesses the input and
decodes escapes. URL checks do not depend on rule structure. Colour checks
apply to declaration values only, so `#add` in a selector is an id. A hex
colour or colour function is a colour anywhere in a value; a colour name
counts only in a colour-valued position, so `font-family: Arial Black` passes.
A custom property is colour-valued when a colour position reads it through
var(), directly or through other custom properties, anywhere in the document.
"""
from __future__ import annotations

import re

from collections import defaultdict

from collections.abc import Iterator

from app.content.source_html_rules import (
    COLOUR_ARGUMENT_FUNCTIONS,
    COLOUR_FUNCTIONS,
    COLOUR_PROPERTIES,
    COLOUR_PROPERTY_PREFIXES,
    FONT_DATA_URL,
    HEX_COLOUR,
    IMAGE_DATA_URL,
    NAMED_COLOURS,
    THEME_TOKEN_PREFIXES,
    URL_STRING_FUNCTIONS,
    _fail,
)

_SPACE = ' \t\n'
_NAME = re.compile(r'(?:[A-Za-z0-9_\-\u0080-\U0010ffff]|\\(?:[0-9A-Fa-f]{1,6}[ \t\n]?|[^\n0-9A-Fa-f]))+')
_ESCAPE = re.compile(r'\\(?:([0-9A-Fa-f]{1,6})[ \t\n]?|(\n)|(.))', re.S)
_VENDOR = re.compile(r'\A-(?:webkit|moz|ms|o)-')


def _preprocess(css: str) -> str:
    """CSS Syntax 3 § 3.3: CRLF, CR and FF become LF; NUL becomes U+FFFD."""
    return re.sub(r'\r\n?|\f', '\n', css).replace('\x00', '�')


def _decode(raw: str) -> str:
    def replace(match: re.Match) -> str:
        digits, newline, char = match.groups()
        if newline is not None:
            return ''
        if digits is None:
            return char
        codepoint = int(digits, 16)
        return chr(codepoint) if 0 < codepoint <= 0x10ffff and not 0xd800 <= codepoint <= 0xdfff else '�'
    return _ESCAPE.sub(replace, raw)


def _string(css: str, index: int) -> tuple[str, int]:
    quote, start = css[index], index + 1
    index = start
    while index < len(css) and css[index] != quote:
        if css[index] == '\n':
            break  # bad string: it ends at the newline
        index += 2 if css[index] == '\\' else 1
    return _decode(css[start:min(index, len(css))]), min(index + 1, len(css))


def _tokens(css: str) -> Iterator[tuple[str, str]]:
    """Yield (kind, value): ident, function, hash, at, url, string, number, ws or delim."""
    index = 0
    while index < len(css):
        char = css[index]
        if css.startswith('/*', index):
            end = css.find('*/', index + 2)
            index = len(css) if end < 0 else end + 2
            yield 'ws', ' '
        elif char in _SPACE:
            while index < len(css) and css[index] in _SPACE:
                index += 1
            yield 'ws', ' '
        elif char in '"\'':
            value, index = _string(css, index)
            yield 'string', value
        elif char in '#@' and (name := _NAME.match(css, index + 1)):
            index = name.end()
            yield ('hash' if char == '#' else 'at'), _decode(name.group())
        elif name := _NAME.match(css, index):
            raw, index = name.group(), name.end()
            if raw[0].isdigit():
                yield 'number', raw  # numbers and dimensions are never colours
                continue
            value = _decode(raw)
            value = value if value.startswith('--') else value.lower()  # custom property names keep case
            if index < len(css) and css[index] == '(':
                index += 1
                if value == 'url':
                    lookahead = index
                    while lookahead < len(css) and css[lookahead] in _SPACE:
                        lookahead += 1
                    if lookahead >= len(css) or css[lookahead] not in '"\'':
                        end = index
                        while end < len(css) and css[end] != ')':
                            end += 2 if css[end] == '\\' else 1
                        yield 'url', _decode(css[index:end]).strip(_SPACE)
                        index = end + 1
                        continue
                yield 'function', value
            else:
                yield 'ident', value
        else:
            index += 1
            yield 'delim', char


def check_same_document_urls(value: str, where: str) -> None:
    """An SVG animation value: every url() target must be a same-document `#id` reference."""
    functions: list[str] = []
    for kind, token in _tokens(_preprocess(value)):
        if (kind == 'url' or (kind == 'string' and functions and functions[-1] in URL_STRING_FUNCTIONS)) \
                and not token.startswith('#'):
            _fail('source_external_resource', f'{where}: url()')
        if kind == 'function' or (kind, token) == ('delim', '('):
            functions.append(token if kind == 'function' else '')
        elif (kind, token) == ('delim', ')') and functions:
            functions.pop()


def _check_url(url: str, font_face: bool, where: str) -> None:
    # `#id` is a same-document reference (gradient, clip path, mask, marker).
    if url.startswith('#') or IMAGE_DATA_URL.match(url) or (font_face and FONT_DATA_URL.match(url)):
        return
    _fail('source_external_resource', f'{where}: url()')


def _colour_property(name: str) -> bool:
    name = _VENDOR.sub('', name)
    return name in COLOUR_PROPERTIES or name.endswith('-color') or name.startswith(COLOUR_PROPERTY_PREFIXES)


# Shorthands that set a colour, by exact name. The prefix match above also covers longhands
# such as text-decoration-line, which hold no colour; that is harmless for a declaration value,
# where only colour names refuse, but not for an animation target, which refuses outright.
_COLOUR_SHORTHAND = re.compile(
    r'(?:background|outline|text-decoration|text-emphasis|column-rule'
    r'|border(?:-(?:top|right|bottom|left|block|inline)(?:-(?:start|end))?)?)\Z')


def colour_target(name: str) -> bool:
    """An exactly colour-valued property: a colour longhand, or a shorthand that sets a colour."""
    name = _VENDOR.sub('', name)
    return name in COLOUR_PROPERTIES or name.endswith('-color') or bool(_COLOUR_SHORTHAND.match(name))


def _colour_arguments(function: str) -> bool:
    return function.endswith('gradient') or function in COLOUR_ARGUMENT_FUNCTIONS


class SourceCss:
    """Scans every stylesheet and CSS-valued attribute of one source.

    URL checks, hex colours, colour functions and colour names in colour
    positions refuse at once. Colour names in custom properties wait for
    `finish`, which follows var() references from colour positions.

    Custom property definitions merge by name across all rules and scopes,
    so `.a{--x:Black;font-family:var(--x)} .b{--x:var(--doc-fg);color:var(--x)}`
    is refused although no single element reads Black as a colour. This is
    deliberately conservative: the author can rename one of the variables.
    """

    def __init__(self) -> None:
        self._named: dict[str, str] = {}  # custom property -> where a colour name sets it
        self._aliases: defaultdict[str, set[str]] = defaultdict(set)
        self._colour_reads: set[str] = set()

    def stylesheet(self, css: str, where: str) -> None:
        self._scan(css, where, in_block=False)

    def declarations(self, css: str, where: str) -> None:
        self._scan(css, where, in_block=True)

    def value(self, name: str, value: str, where: str) -> None:
        """One CSS-valued attribute, such as an SVG `clip-path`."""
        self._scan(f'{name}:{value}', where, in_block=True)

    def finish(self) -> None:
        pending, seen = list(self._colour_reads), set()
        while pending:
            name = pending.pop()
            if name in seen:
                continue
            seen.add(name)
            if name in self._named:
                _fail('source_color_literal', self._named[name])
            pending.extend(self._aliases[name])

    def _declaration(self, segment: list[tuple[str, str]], where: str, block: str) -> None:
        tokens = [token for token in segment if token[0] != 'ws']
        if len(tokens) < 2 or tokens[0][0] != 'ident' or tokens[1] != ('delim', ':'):
            return  # not a declaration; browsers drop it
        name = tokens[0][1]
        where = f'{where}: {name}'
        if name.startswith(THEME_TOKEN_PREFIXES):
            _fail('source_color_literal', where)
        # `initial-value` in `@property --x { ... }` also sets --x.
        custom = name if name.startswith('--') else block if name == 'initial-value' and block.startswith('--') else None
        colour_property = custom is None and _colour_property(name)
        functions: list[str] = []
        colour_functions = 0  # open functions whose arguments are colours; a count keeps this linear
        for index, (kind, value) in enumerate(tokens[2:], 2):
            colour_position = colour_property or colour_functions > 0
            if (kind == 'hash' and HEX_COLOUR.match(value)) or (kind == 'function' and value in COLOUR_FUNCTIONS):
                _fail('source_color_literal', where)
            if kind == 'ident' and value in NAMED_COLOURS:
                if colour_position:
                    _fail('source_color_literal', where)
                if custom:
                    self._named.setdefault(custom, where)
            reference = index > 2 and tokens[index - 1] == ('function', 'var') and kind == 'ident'
            if reference and colour_position:
                self._colour_reads.add(value)
            elif reference and custom:
                self._aliases[custom].add(value)
            if kind == 'function' or (kind, value) == ('delim', '('):
                functions.append(value if kind == 'function' else '')
                colour_functions += _colour_arguments(functions[-1])
            elif (kind, value) == ('delim', ')') and functions:
                colour_functions -= _colour_arguments(functions.pop())

    def _scan(self, css: str, where: str, *, in_block: bool) -> None:
        """Check every url and every declaration; `in_block` parses a declaration list."""
        blocks = [''] if in_block else []  # '@font-face', a custom property for @property, or ''
        functions: list[str] = []
        segment: list[tuple[str, str]] = []
        for kind, value in _tokens(_preprocess(css)):
            if kind == 'at' and value.lower() == 'import':
                _fail('source_external_resource', f'{where}: @import')
            if kind == 'url' or (kind == 'string' and functions and functions[-1] in URL_STRING_FUNCTIONS):
                _check_url(value, bool(blocks) and blocks[-1] == '@font-face', where)
            if kind == 'function':
                functions.append(value)
            elif kind == 'delim' and value == '(':
                functions.append('')
            elif kind == 'delim' and value == ')':
                if functions:
                    functions.pop()
            elif kind == 'delim' and value == '{' and not functions:
                blocks.append(_block(segment, where))
                segment = []
                continue
            elif kind == 'delim' and value in ';}' and not functions:
                self._declaration(segment, where, blocks[-1] if blocks else '')
                segment = []
                if value == '}' and blocks:
                    blocks.pop()
                continue
            segment.append((kind, value))
        self._declaration(segment, where, blocks[-1] if blocks else '')


def _block(prelude: list[tuple[str, str]], where: str) -> str:
    tokens = [token for token in prelude if token[0] != 'ws']
    if tokens and tokens[0][0] == 'at' and tokens[0][1].lower() == 'font-face':
        return '@font-face'
    if len(tokens) > 1 and tokens[0][0] == 'at' and tokens[0][1].lower() == 'property' and tokens[1][0] == 'ident':
        if tokens[1][1].startswith(THEME_TOKEN_PREFIXES):
            _fail('source_color_literal', f'{where}: @property {tokens[1][1]}')  # re-registers an app token
        return tokens[1][1]
    return ''
