"""Shared CSS lexical layer: tokenizing, comment removal, and escape decoding.

Policy modules own every refusal. ``deck_html_styles`` (frozen deck_html_v1)
and ``output_html_styles`` (output_html_v1) map ``CSSLexError`` to their own
rule names, so a change here can change verdicts in both formats.
"""
from __future__ import annotations

from typing import NamedTuple


class CSSLexError(ValueError):
    """An unterminated comment or string, a raw newline in a string, or a dangling escape."""


class Token(NamedTuple):
    kind: str  # 'comment', 'string', 'ident' or 'delim'
    start: int
    end: int
    # Decoded identifier (case kept), decoded string body, or the delimiter character.
    value: str
    # Source text; comments inside an identifier become spaces, so offsets stay fixed.
    text: str


def skip_comments(css: str, index: int) -> int:
    while css.startswith('/*', index):
        end = css.find('*/', index + 2)
        if end < 0:
            raise CSSLexError
        index = end + 2
    return index


def decode_escape(css: str, index: int, *, in_string: bool = False) -> tuple[str, int]:
    index += 1
    if not in_string:
        index = skip_comments(css, index)
    if index == len(css):
        raise CSSLexError
    if css[index] in '\n\f':
        if not in_string:
            raise CSSLexError
        return '', index + 1
    digits = []
    while index < len(css) and len(digits) < 6 and css[index] in '0123456789abcdefABCDEF':
        digits.append(css[index])
        index += 1
        if not in_string:
            index = skip_comments(css, index)
    if not digits:
        return css[index], index + 1
    codepoint = int(''.join(digits), 16)
    if index < len(css) and css[index] in ' \t\n\f':
        index += 1
    value = chr(codepoint) if 0 < codepoint <= 0x10ffff and not 0xd800 <= codepoint <= 0xdfff else '�'
    return value, index


def _identifier_char(char: str) -> bool:
    return char.isalnum() or char in '_-' or ord(char) >= 128


def tokenize(css: str) -> list[Token]:
    """Split CSS into one token list. Comments inside identifiers join their parts,
    so ``ur/**/l`` decodes as ``url``; escapes decode before any policy check."""
    tokens = []
    index = 0
    while index < len(css):
        start = index
        char = css[index]
        if css.startswith('/*', index):
            index = skip_comments(css, index)
            tokens.append(Token('comment', start, index, '', ' ' * (index - start)))
            continue
        if char in '"\'':
            index += 1
            decoded = []
            while index < len(css) and css[index] != char:
                if css[index] in '\n\f':
                    raise CSSLexError
                if css[index] == '\\':
                    value, index = decode_escape(css, index, in_string=True)
                    decoded.append(value)
                else:
                    decoded.append(css[index])
                    index += 1
            if index == len(css):
                raise CSSLexError
            index += 1
            tokens.append(Token('string', start, index, ''.join(decoded), css[start:index]))
            continue
        if _identifier_char(char) or char == '\\':
            decoded, pieces = [], []
            piece_start = index
            while index < len(css):
                if css.startswith('/*', index):
                    pieces.append(css[piece_start:index])
                    comment_start = index
                    index = skip_comments(css, index)
                    pieces.append(' ' * (index - comment_start))
                    piece_start = index
                elif css[index] == '\\':
                    value, index = decode_escape(css, index)
                    decoded.append(value)
                elif _identifier_char(css[index]):
                    decoded.append(css[index])
                    index += 1
                else:
                    break
            pieces.append(css[piece_start:index])
            tokens.append(Token('ident', start, index, ''.join(decoded), ''.join(pieces)))
            continue
        tokens.append(Token('delim', start, index + 1, char, char))
        index += 1
    return tokens
