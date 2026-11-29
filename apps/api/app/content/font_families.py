"""The font-family grammar shared by set_font and bundle looks."""

import re

_NAME = r'-?[A-Za-z_][A-Za-z0-9_-]*'
_FAMILY = rf'''(?:"[^"\\<\n]*"|'[^'\\<\n]*'|{_NAME}(?: +{_NAME})*)'''
_FAMILY_LIST = re.compile(rf' *{_FAMILY}(?: *, *{_FAMILY})* *\Z')
_KEYWORDS = frozenset({'inherit', 'initial', 'unset', 'revert', 'revert-layer', 'default'})


def valid_font_family(value: object) -> bool:
    return (isinstance(value, str) and len(value) <= 200 and _FAMILY_LIST.fullmatch(value) is not None
            and not _KEYWORDS.intersection(item.strip().lower() for item in value.split(',')))
