"""The compiled control-character rule equals the per-character rule it replaced."""

from __future__ import annotations

import random
import unicodedata

import pytest

from app.content.control_characters import CONTROL_CHARACTER, REFUSED_RANGES
from app.content.deck_html_rules import DEFAULT_IGNORABLE_CODE_POINT_RANGES


def _refused(value: str, index: int) -> bool:
    """The former deck_html._check_controls rule for one position."""
    char = value[index]
    codepoint = ord(char)
    if char in '︎️' and index > 0 and value[index - 1] not in '︎️':
        return False
    return char not in '\t\n‌‍' and (
        unicodedata.category(char) in {'Cf', 'Co', 'Cc'}
        or any(start <= codepoint <= end for start, end in DEFAULT_IGNORABLE_CODE_POINT_RANGES)
        or 0xfdd0 <= codepoint <= 0xfdef or codepoint & 0xffff in {0xfffe, 0xffff})


def test_refused_ranges_match_the_unicode_database():
    refused = [codepoint for codepoint in range(0x110000)
               if codepoint not in (0xfe0e, 0xfe0f) and _refused('a' + chr(codepoint), 1)]
    ranges = []
    for codepoint in refused:
        if ranges and ranges[-1][1] == codepoint - 1:
            ranges[-1][1] = codepoint
        else:
            ranges.append([codepoint, codepoint])
    assert tuple(map(tuple, ranges)) == REFUSED_RANGES, unicodedata.unidata_version


@pytest.mark.parametrize("value", [
    "", "plain", "a️", "️", "a︎️", "︎︎", "tab\tand\nnewline", "zw‌j‍",
    "\r", "­", "‮", "", "\U0010fffd", "﷐", "\U0001fffe", "\U000e0001", "\ud800",
])
def test_known_values_keep_their_verdict(value):
    assert bool(CONTROL_CHARACTER.search(value)) == any(_refused(value, index) for index in range(len(value)))


def test_random_strings_keep_their_verdict():
    rng = random.Random(16)
    pool = [*'ab \t\n\r', '︎', '️', '‌', '‍', '­', '؀', '', '￾',
            '\U0001f600', '\U000e0020', '͏', '⁠', 'ㅤ', 'é', '中']
    for _ in range(20_000):
        value = ''.join(rng.choice(pool) for _ in range(rng.randint(0, 6)))
        assert bool(CONTROL_CHARACTER.search(value)) == any(_refused(value, i) for i in range(len(value))), repr(value)
