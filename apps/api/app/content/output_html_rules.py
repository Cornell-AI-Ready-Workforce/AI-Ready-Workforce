"""Constants, refusal type and violation collector for output_html_v1."""
from __future__ import annotations

import json
import re

from pathlib import Path
from typing import Any, NoReturn

# The declarative tables live in resources/output_html_rules.json. The browser mirror reads a
# generated copy (apps/app/scripts/generate-output-rules.mjs); the algorithms stay in code.
RULES: dict[str, Any] = json.loads(
    (Path(__file__).resolve().parents[1] / 'resources/output_html_rules.json').read_text(encoding='utf-8'))
_LIMITS = RULES['limits']
_TAGS = RULES['tags']

MAX_BYTES: int = _LIMITS['max_bytes']
# libxml2 refuses a document whose elements nest deeper than this (html is depth 1), so a
# stored file must stay within it to read back (html_input on a document, inline_markup on an edit).
MAX_DEPTH: int = _LIMITS['max_depth']
# Every attribute value, in characters after parsing (attribute_size). libxml2 escapes a long
# value in quadratic time, so the cap bounds each write; added before any output was stored.
MAX_ATTRIBUTE_CHARS: int = _LIMITS['max_attribute_chars']
MAX_OPS: int = _LIMITS['max_ops']
MAX_VIOLATIONS: int = _LIMITS['max_violations']
MAX_DETAIL: int = _LIMITS['max_detail']
PROFILES: tuple[str, ...] = tuple(RULES['profiles'])
ID_PATTERN = re.compile(r'[a-z0-9][a-z0-9-]{0,63}\Z')

TEXT_TAGS = frozenset(_TAGS['text'])
INLINE_TAGS = frozenset(_TAGS['inline'])
STRUCTURAL_TAGS = frozenset(_TAGS['structural'])
DOCUMENT_TAGS = frozenset(_TAGS['document'])
FLOW_TAGS = frozenset(_TAGS['flow'])
# lxml's HTML parser lowercases SVG names (linearGradient -> lineargradient).
SVG_TAGS = frozenset(_TAGS['svg'])
# H24: childless SVG shapes may self-close inside svg; lxml and browsers both parse them empty.
SVG_SELF_CLOSING = frozenset(_TAGS['svg_self_closing'])
SVG_ID_TAGS: dict[str, str] = RULES['svg_id_tags']
SVG_ATTRIBUTES = frozenset(RULES['svg_attributes'])
PAINT_ATTRIBUTES = frozenset(RULES['paint_attributes'])
FORBIDDEN_TAGS = frozenset(_TAGS['forbidden'])
ATTRIBUTES = {tag: frozenset(names) for tag, names in RULES['attributes'].items()}
# HTML caps colspan at 1000 and rowspan at 65534; rowspan=0 would span the whole group.
SPAN_LIMITS: dict[str, int] = _LIMITS['span']
LAYOUTS = frozenset(RULES['layouts'])
CHART_KINDS: tuple[str, ...] = tuple(RULES['chart_kinds'])
MAX_SERIES: int = _LIMITS['max_series']
MAX_CHART_ROWS: int = _LIMITS['max_chart_rows']
# H26: a table's span area, sum of colspan x effective rowspan, bounds its projection.
MAX_TABLE_AREA: int = _LIMITS['max_table_area']
CHART_VALUE = re.compile(r'[+-]?[$€£¥]?(?:[0-9]{1,3}(?:,[0-9]{3})*|[0-9]+)(?:\.[0-9]+)?%?\Z')
EMAIL_FIELDS: tuple[str, ...] = tuple(RULES['email_fields'])
REQUIRED_EMAIL_FIELDS = frozenset(RULES['required_email_fields'])
COLOR_TOKENS = frozenset(RULES['color_tokens'])
# H10 token values per app theme; stored HTML names the tokens only.
THEMES: dict[str, dict[str, str]] = RULES['theme']
# WCAG 2 contrast ratio that a text token must reach on its block's background token.
MIN_CONTRAST: float = _LIMITS['min_contrast']
# CSS Color 4 named and system colours (including deprecated system colours).
NAMED_COLORS = frozenset(RULES['named_colors'])
COLOR_FUNCTIONS = frozenset(RULES['color_functions'])
# The nearest allowed tag for a refused one; a refusal names no hint when none fits.
TAG_HINTS: dict[str, str] = RULES['tag_hints']
# Each operation's allowed and required fields.
OP_FIELDS = {kind: (frozenset(fields['allowed']), frozenset(fields['required']))
             for kind, fields in RULES['op_fields'].items()}


class OutputHTMLValidationError(ValueError):
    """A contract refusal. The message names only the rule; location fields stay
    off the log line because detail can quote candidate CSS."""

    def __init__(self, rule: str, element_id: str | None = None, detail: str | None = None,
                 hint: str | None = None, op_kind: str | None = None):
        self.rule = rule
        self.element_id = element_id if isinstance(element_id, str) and ID_PATTERN.fullmatch(element_id) else None
        self.detail = detail[:MAX_DETAIL] if isinstance(detail, str) and detail else None
        self.hint = hint
        self.op_kind = op_kind
        self.violations: list[dict[str, Any]] = []
        super().__init__(f'output_html: {rule}')

    def diagnostic(self) -> dict[str, Any]:
        return {'rule': self.rule, 'element_id': self.element_id, 'detail': self.detail, 'hint': self.hint}


def _fail(rule: str, element_id: str | None = None, detail: str | None = None,
          hint: str | None = None) -> NoReturn:
    raise OutputHTMLValidationError(rule, element_id, detail, hint)


class Checks:
    """Fail fast by default; collect across phases before selecting further faults.

    Retain the first error, at most MAX_VIOLATIONS other rules and that many repeats:
    2 * MAX_VIOLATIONS + 1 records (21 today). Each failure needs constant bookkeeping;
    selection visits at most 20 diagnostics, regardless of the input's fault count.
    """

    def __init__(self, collect: bool = False):
        self.collect = collect
        self.first: OutputHTMLValidationError | None = None
        self.rules: dict[str, dict[str, Any]] = {}
        self.repeats: list[dict[str, Any]] = []

    def run(self, check, *args, **kwargs) -> bool:
        try:
            check(*args, **kwargs)
            return True
        except OutputHTMLValidationError as error:
            if not self.collect:
                raise
            if self.first is None:
                self.first = error
            elif error.rule != self.first.rule and error.rule not in self.rules:
                if len(self.rules) < MAX_VIOLATIONS:
                    self.rules[error.rule] = error.diagnostic()
            elif len(self.repeats) < MAX_VIOLATIONS:
                self.repeats.append(error.diagnostic())
            return False

    def finish(self) -> None:
        if self.first is not None:
            self.first.violations = [*self.rules.values(), *self.repeats][:MAX_VIOLATIONS]
            raise self.first
