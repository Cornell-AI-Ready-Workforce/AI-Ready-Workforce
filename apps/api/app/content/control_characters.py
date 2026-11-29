"""The characters the deck and output contracts refuse (`control_character`), as one compiled regex.

A character is refused when its Unicode category is Cf, Co or Cc, when it is in
deck_html_rules.DEFAULT_IGNORABLE_CODE_POINT_RANGES, or when it is a noncharacter, except tab,
line feed, U+200C and U+200D. U+FE0E and U+FE0F are allowed directly after a character that is
not one of them (typed emoji). REFUSED_RANGES is that rule evaluated over every code point with
Python's unicodedata (Unicode 16.0.0), without U+FE0E and U+FE0F; test_control_characters.py
evaluates it again and compares, so a Unicode upgrade cannot change verdicts silently.
"""
from __future__ import annotations

import re

REFUSED_RANGES = (
    (0x0000, 0x0008), (0x000b, 0x001f), (0x007f, 0x009f), (0x00ad, 0x00ad), (0x034f, 0x034f),
    (0x0600, 0x0605), (0x061c, 0x061c), (0x06dd, 0x06dd), (0x070f, 0x070f), (0x0890, 0x0891),
    (0x08e2, 0x08e2), (0x115f, 0x1160), (0x17b4, 0x17b5), (0x180b, 0x180f), (0x200b, 0x200b),
    (0x200e, 0x200f), (0x202a, 0x202e), (0x2060, 0x206f), (0x3164, 0x3164), (0xe000, 0xf8ff),
    (0xfdd0, 0xfdef), (0xfe00, 0xfe0d), (0xfeff, 0xfeff), (0xffa0, 0xffa0), (0xfff0, 0xfffb),
    (0xfffe, 0xffff), (0x110bd, 0x110bd), (0x110cd, 0x110cd), (0x13430, 0x1343f),
    (0x1bca0, 0x1bca3), (0x1d173, 0x1d17a), (0x1fffe, 0x1ffff), (0x2fffe, 0x2ffff),
    (0x3fffe, 0x3ffff), (0x4fffe, 0x4ffff), (0x5fffe, 0x5ffff), (0x6fffe, 0x6ffff),
    (0x7fffe, 0x7ffff), (0x8fffe, 0x8ffff), (0x9fffe, 0x9ffff), (0xafffe, 0xaffff),
    (0xbfffe, 0xbffff), (0xcfffe, 0xcffff), (0xdfffe, 0xe0fff), (0xefffe, 0x10ffff),
)
# A refused character, or a variation selector at the start or after another selector.
CONTROL_CHARACTER = re.compile(
    '[' + ''.join(f'\\U{start:08x}-\\U{end:08x}' for start, end in REFUSED_RANGES) + ']'
    '|(?<![^︎️])[︎️]'
)
