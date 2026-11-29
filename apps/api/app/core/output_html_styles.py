"""output_html_v1 CSS policy (H13): bounded, per-declaration checks.

It shares the lexical layer with deck_html_v1 (``css_lexer``) but not the frozen
deck policy. Rule bodies parse recursively, so ``@media`` and ``@supports``
contents get the same checks; the validator never computes the cascade.
"""
from __future__ import annotations

import re

from typing import NamedTuple

from app.core.css_lexer import (
    CSSLexError,
    Token,
    tokenize,
)

from app.content.output_html_rules import (
    Checks,
    _fail,
)

from app.core.output_html_allowlist import (
    selector_kind,
)

from app.core.output_html_declarations import (
    check_declaration,
    check_functions,
    check_same_color,
    words,
)


class Declaration(NamedTuple):
    name: str
    value: list[Token]
    raw: str


class Rule(NamedTuple):
    at: str | None  # lowercased at-rule name; None for a style rule
    prelude: list[Token]
    body: list | None  # child rules, declarations, or None for statements and skipped blocks


def _space(token: Token) -> bool:
    return token.kind == 'delim' and token.value.isspace()


def _is(token: Token, chars: str) -> bool:
    return token.kind == 'delim' and token.value in chars


def _strip(tokens: list[Token]) -> list[Token]:
    start, end = 0, len(tokens)
    while start < end and _space(tokens[start]):
        start += 1
    while end > start and _space(tokens[end - 1]):
        end -= 1
    return tokens[start:end]


def _nest(token: Token, stack: list[str], element_id: str | None = None) -> None:
    """Track ( and [ like the CSS parser does; a brace inside them, or a closer
    that does not match, would make the browser group rules differently."""
    if _is(token, '(['):
        stack.append(')' if token.value == '(' else ']')
    elif _is(token, ')]'):
        if not stack or stack.pop() != token.value:
            _fail('css_declaration', element_id, token.value)
    elif stack and _is(token, '{}'):
        _fail('css_declaration', element_id, token.value)


def _lex(css: str, element_id: str | None) -> list[Token]:
    if '<' in css:
        _fail('unsafe_css', element_id, '<')
    try:
        tokens = [token for token in tokenize(css) if token.kind != 'comment']
    except CSSLexError:
        _fail('unsafe_css', element_id)
    for index, token in enumerate(tokens):
        if _is(token, '!'):
            # Skip the spaces after '!' in place: slicing the rest per '!' is quadratic.
            after = index + 1
            while after < len(tokens) and _space(tokens[after]):
                after += 1
            if after < len(tokens) and tokens[after].kind == 'ident' and tokens[after].value.lower() == 'important':
                _fail('unsafe_css', element_id, '!important')
    return tokens


def _declarations(css: str, tokens: list[Token], index: int, closing: bool,
                  element_id: str | None) -> tuple[list[Declaration], int]:
    declarations = []
    start = index
    stack: list[str] = []
    while True:
        if index == len(tokens):
            if closing or stack:
                _fail('css_declaration', element_id)
            token = None
        else:
            token = tokens[index]
            _nest(token, stack, element_id)
            if _is(token, '{') or (_is(token, '}') and not closing):
                # Nested rules would escape the selector checks.
                _fail('css_declaration', element_id, token.value)
        if token is None or (not stack and _is(token, ';}')):
            chunk = _strip(tokens[start:index])
            if chunk:
                colon = next((position for position, part in enumerate(chunk) if _is(part, ':')), None)
                name = _strip(chunk[:colon]) if colon else []
                value = _strip(chunk[colon + 1:]) if colon else []
                if len(name) != 1 or name[0].kind != 'ident' or not value:
                    _fail('css_declaration', element_id, words(chunk))
                declarations.append(Declaration(name[0].value, value, css[value[0].start:value[-1].end]))
            start = index + 1
            if token is None or token.value == '}':
                return declarations, index + 1
        index += 1


def _skip_block(tokens: list[Token], index: int) -> int:
    depth = 1
    while index < len(tokens):
        if _is(tokens[index], '{'):
            depth += 1
        elif _is(tokens[index], '}'):
            depth -= 1
            if depth == 0:
                return index + 1
        index += 1
    _fail('css_declaration')


MAX_NESTING = 8


def _rules(css: str, tokens: list[Token], index: int, depth: int) -> tuple[list[Rule], int]:
    """Parse rules; @media and @supports nest at most MAX_NESTING levels."""
    nested = depth > 0
    rules = []
    while True:
        while index < len(tokens) and _space(tokens[index]):
            index += 1
        if index == len(tokens):
            if nested:
                _fail('css_declaration')
            return rules, index
        if _is(tokens[index], '}'):
            if not nested:
                _fail('css_declaration', None, '}')
            return rules, index + 1
        start = index
        stack: list[str] = []
        while index < len(tokens) and (stack or not _is(tokens[index], '{;}')):
            _nest(tokens[index], stack)
            index += 1
        prelude = tokens[start:index]
        if not prelude or stack or index == len(tokens) or _is(tokens[index], '}'):
            _fail('css_declaration', None, words(prelude))
        at = None
        if _is(prelude[0], '@'):
            if len(prelude) < 2 or prelude[1].kind != 'ident':
                _fail('css_declaration', None, '@')
            at = prelude[1].value.lower()
        elif _is(tokens[index], ';'):
            _fail('css_declaration', None, words(prelude))
        if _is(tokens[index], ';'):
            rules.append(Rule(at, prelude, None))
            index += 1
        elif at in ('media', 'supports'):
            if depth >= MAX_NESTING:
                _fail('css_at_rule', None, '@' + at, f'at most {MAX_NESTING} nested at-rules')
            children, index = _rules(css, tokens, index + 1, depth + 1)
            rules.append(Rule(at, prelude, children))
        elif at is not None:
            rules.append(Rule(at, prelude, None))
            index = _skip_block(tokens, index + 1)
        else:
            declarations, index = _declarations(css, tokens, index + 1, True, None)
            rules.append(Rule(None, prelude, declarations))


def _selectors(prelude: list[Token]) -> list[list[Token]]:
    selectors, current, depth = [], [], 0
    for token in prelude:
        depth += _is(token, '([') - _is(token, ')]')
        if depth == 0 and _is(token, ','):
            selectors.append(_strip(current))
            current = []
        else:
            current.append(token)
    selectors.append(_strip(current))
    return selectors


MAX_SELECTOR_NESTING = 8


def _branches_kind(compound: list[Token], depth: int) -> str | None:
    """The kind every positive :is()/:where() branch proves, or None when the branches
    are mixed or unknown. Only a group at the compound's top level counts: one inside
    :not(), :has(), :nth-child(... of ...) or an attribute bracket proves nothing."""
    kinds = set()
    index = outer = 0
    while index < len(compound) - 2:
        if (outer == 0 and _is(compound[index], ':') and compound[index + 1].kind == 'ident'
                and compound[index + 1].value.lower() in ('is', 'where') and _is(compound[index + 2], '(')):
            level, end = 0, index + 2
            for end in range(index + 2, len(compound)):
                level += _is(compound[end], '([') - _is(compound[end], ')]')
                if level == 0:
                    break
            kinds |= {_subject_kind(branch, depth + 1) for branch in _selectors(compound[index + 3:end])}
            index = end
        else:
            outer += _is(compound[index], '([') - _is(compound[index], ')]')
        index += 1
    element_kinds = kinds - {'any', 'pseudo', 'marker', 'other'}
    return element_kinds.pop() if len(kinds) == 1 and element_kinds else None


def _subject_kind(selector: list[Token], depth: int = 0) -> str:
    """The element kind of the last compound selector: its type selector, its
    pseudo-element (single-colon :before and :after included), or the kind its
    :is()/:where() branches agree on (nesting limited, else unknown)."""
    start = level = 0
    for index, token in enumerate(selector):
        level += _is(token, '([') - _is(token, ')]')
        if level == 0 and (_space(token) or _is(token, '>+~')):
            start = index + 1
    compound = _strip(selector[start:])
    pseudo = None
    level = 0
    for index, token in enumerate(compound[1:], 1):
        level += _is(compound[index - 1], '([') - _is(compound[index - 1], ')]')
        if level == 0 and token.kind == 'ident' and _is(compound[index - 1], ':'):
            name = token.value.lower()
            double = index > 1 and _is(compound[index - 2], ':')
            if double or name in ('before', 'after', 'first-letter', 'first-line'):
                pseudo = name
    tag = compound[0].value.lower() if compound and compound[0].kind == 'ident' else None
    if tag is None and pseudo is None and depth < MAX_SELECTOR_NESTING:
        branches = _branches_kind(compound, depth)
        if branches is not None:
            return branches
    return selector_kind(tag, pseudo)


def _check_rule(rule: Rule, top: bool, fragments: dict[str, str], checks: Checks) -> None:
    if rule.at is not None:
        name = '@' + rule.at
        if rule.at in ('import', 'font-face'):
            _fail('css_external', None, name)
        if rule.at == 'counter-style':
            _fail('css_content', None, name)
        if rule.at not in ('media', 'supports') or rule.body is None:
            _fail('css_at_rule', None, name)
        check_functions(rule.prelude, detail=words(rule.prelude))
        for child in rule.body:
            checks.run(_check_rule, child, False, fragments, checks)
        return
    selectors = _selectors(rule.prelude)
    for selector in selectors:
        if not selector:
            _fail('css_declaration', None, words(rule.prelude))
        check_functions(selector, detail=words(selector))
        for first, second in zip(selector, selector[1:]):
            if _is(first, ':') and second.kind == 'ident' and second.value.lower() in (
                    'host', 'host-context', 'slotted', 'part'):
                _fail('css_host', None, words(selector), ':root')
    kinds = frozenset(_subject_kind(selector) for selector in selectors)
    notes = top and [words(selector) for selector in selectors] == ['aside[data-notes]']
    for declaration in rule.body:
        checks.run(check_declaration, declaration.name, declaration.value, kinds=kinds, notes=notes,
                   fragments=fragments)
    check_same_color([(declaration.name, declaration.value) for declaration in rule.body])


def check_stylesheet(css: str, *, profile: str, fragments: dict[str, str], checks: Checks) -> None:
    """Check the document stylesheet; ``fragments`` maps SVG ids to 'paint' or 'clip'."""
    tokens = _lex(css, None)
    rules, _ = _rules(css, tokens, 0, 0)
    aspect_ratio = False
    for rule in rules:
        checks.run(_check_rule, rule, True, fragments, checks)
        if rule.at is None and 'section[data-slide]' in (words(selector) for selector in _selectors(rule.prelude)):
            for declaration in rule.body:
                if declaration.name.lower() == 'aspect-ratio':
                    aspect_ratio = bool(re.fullmatch(r'16\s*/\s*9', words(declaration.value)))
    if profile == 'deck' and not aspect_ratio:
        _fail('slide_aspect_ratio', None, None, 'section[data-slide]{aspect-ratio:16/9}')


def style_declarations(value: str, element_id: str | None) -> list[Declaration]:
    tokens = _lex(value, element_id)
    return _declarations(value, tokens, 0, False, element_id)[0]


def check_style_attribute(value: str, *, kind: str, fragments: dict[str, str],
                          element_id: str | None) -> list[Declaration]:
    declarations = style_declarations(value, element_id)
    for declaration in declarations:
        check_declaration(declaration.name, declaration.value, kinds=frozenset({kind}), fragments=fragments,
                          element_id=element_id)
    check_same_color([(declaration.name, declaration.value) for declaration in declarations], element_id)
    return declarations
