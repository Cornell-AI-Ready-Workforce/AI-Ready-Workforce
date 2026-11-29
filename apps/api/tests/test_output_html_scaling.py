"""The output validator stays linear on adversarial input, and an edit never stores what a read refuses."""

from __future__ import annotations

import math
import time

import pytest

from app.content.formats import canonical_write
from app.content.output_html_rules import MAX_DEPTH, OutputHTMLValidationError
from app.core.css_lexer import tokenize
from app.core.output_html import guard_source, parse_output, source_bytes
from app.core.output_html_allowlist import _outside
from app.core.output_html_declarations import _plain_words, _shadow_ok, _var_arguments
from app.core.output_html_operations import apply_ops
from app.core.output_html_styles import _lex
from html_format_helpers import DECK, DOCUMENT

# An absolute time budget fails on a slow runner, so the checks compare two input sizes instead.
# From SMALL to LARGE, linear work grows 8x and quadratic work 64x; MAX_GROWTH sits between them.
SMALL, LARGE = 16 * 1024, 128 * 1024
MAX_GROWTH = 24


def _deep(size: int) -> str:
    return "<span>" * (size // 12) + "</b>" * (size // 12)


def _cpu_seconds(call, size: int) -> float:
    # CPU time excludes preemption by other processes; the best of three removes most other noise.
    best = math.inf
    for _ in range(3):
        start = time.process_time()
        try:
            call(size)
        except OutputHTMLValidationError:
            pass
        best = min(best, time.process_time() - start)
    return best


def _growth(call) -> float:
    return _cpu_seconds(call, LARGE) / _cpu_seconds(call, SMALL)


@pytest.mark.parametrize("call", [
    pytest.param(lambda n: _lex("!" * n, None), id="lex-bang-run"),
    pytest.param(lambda n: _var_arguments(tokenize("var(" * (n // 4))), id="var-arguments"),
    pytest.param(lambda n: _outside("calc(" * (n // 10) + ")" * (n // 10)), id="nested-calls"),
    pytest.param(lambda n: _plain_words("a" * n + " 2px"), id="outline-long-name"),
    pytest.param(lambda n: _shadow_ok("box-shadow", "a" * n + " 1px 1px"), id="shadow-long-name"),
    pytest.param(lambda n: parse_output(DOCUMENT.replace("</style>", "p{outline:" + "a" * n + " 2px}</style>")),
                 id="document-outline-long-name"),
    pytest.param(lambda n: guard_source(_deep(n)), id="guard-unmatched-end-tags"),
    pytest.param(lambda n: source_bytes(_deep(n)), id="syntax-guard-unmatched-end-tags"),
    pytest.param(lambda n: parse_output(DOCUMENT.replace("</style>", "p{color:var(--doc-fg)" + "!" * n + "}</style>")),
                 id="document-bang-run"),
    pytest.param(lambda n: parse_output(DOCUMENT.replace("Revenue grew <strong>4%</strong>.", _deep(n))),
                 id="document-deep-nesting"),
])
def test_adversarial_inputs_scale_linearly(call):
    assert _growth(call) < MAX_GROWTH


def _spans(count: int) -> str:
    return "<span>" * count + "x" + "</span>" * count


@pytest.mark.parametrize(("ops", "element_id"), [
    ([{"kind": "set_text", "id": "p1", "expected_text": "Revenue grew 4%.", "html": _spans(253)}], "p1"),
    ([{"kind": "insert_sibling", "after_id": "p1", "id": "p2", "html": _spans(253)}], "p2"),
])
def test_an_edit_deeper_than_the_parser_reads_is_refused_not_stored(ops, element_id):
    with pytest.raises(OutputHTMLValidationError) as refused:
        apply_ops(DOCUMENT, ops)
    assert (refused.value.rule, refused.value.element_id, refused.value.op_kind) == (
        "inline_markup", element_id, ops[0]["kind"])
    shallower = [{**ops[0], "html": _spans(252)}]
    parse_output(apply_ops(DOCUMENT, shallower))


def test_a_table_cell_is_bounded_at_its_own_depth():
    # Deck cells sit at html/body/main/section/table/tbody/tr/td: depth 8.
    depth = MAX_DEPTH - 8
    cells = [{"id": f"s3-r2c{n}", "html": _spans(depth if n == 1 else 0)} for n in range(1, 5)]
    op = {"kind": "insert_row", "after_id": "s3-r1", "id": "s3-r2", "cells": cells}
    parse_output(apply_ops(DECK, [op]))
    cells[0]["html"] = _spans(depth + 1)
    with pytest.raises(OutputHTMLValidationError, match="inline_markup"):
        apply_ops(DECK, [op])


@pytest.mark.parametrize(("body", "element_id", "name"), [
    ('<p data-id="p1" class="{value}">x</p>', "p1", "class"),
    ('<figure><svg viewBox="0 0 9 9" aria-hidden="true"><path d="{value}"></path></svg>'
     '<figcaption data-id="cap">Logo</figcaption></figure>', None, "d"),
])
def test_every_attribute_value_is_capped(body, element_id, name):
    def document(length: int) -> str:
        return DOCUMENT.replace('<p data-id="p1">Revenue grew <strong>4%</strong>.</p>',
                                body.format(value="M0 0" + "1" * (length - 4) if name == "d" else "a" * length))
    parse_output(document(8_192))
    with pytest.raises(OutputHTMLValidationError) as refused:
        parse_output(document(8_193))
    assert (refused.value.rule, refused.value.element_id, refused.value.detail, refused.value.hint) == (
        "attribute_size", element_id, name, "8192")


def test_an_edit_cannot_add_an_oversized_attribute():
    op = {"kind": "set_text", "id": "p1", "expected_text": "Revenue grew 4%.",
          "html": f'<span class="{"a" * 8_193}">x</span>'}
    with pytest.raises(OutputHTMLValidationError) as refused:
        apply_ops(DOCUMENT, [op])
    # Attribute rules run on the whole document after the batch, so no operation is named.
    assert (refused.value.rule, refused.value.op_kind) == ("attribute_size", None)


@pytest.mark.parametrize("write", [
    pytest.param(lambda: apply_ops(DOCUMENT, [{"kind": "set_text", "id": "p1", "expected_text": "Revenue grew 4%.",
                                               "html": "Revenue fell"}]), id="transaction"),
    pytest.param(lambda: canonical_write(DOCUMENT, {"content_mode": "output_html_v1"}), id="canonical-write"),
])
def test_a_write_serializes_once(monkeypatch, write):
    from app.content import deck_html_rules
    from app.core import output_html, output_html_operations

    calls = []
    original = deck_html_rules._serialize

    def counted(root):
        calls.append(root)
        return original(root)

    monkeypatch.setattr(output_html, "_serialize", counted)
    monkeypatch.setattr(output_html_operations, "_serialize", counted)
    write()
    assert len(calls) == 1


def test_an_adversarial_edit_is_refused_before_any_serialization(monkeypatch):
    from app.content import deck_html_rules
    from app.core import output_html, output_html_operations

    calls = []
    original = deck_html_rules._serialize

    def counted(root):
        calls.append(root)
        return original(root)

    monkeypatch.setattr(output_html, "_serialize", counted)
    monkeypatch.setattr(output_html_operations, "_serialize", counted)

    def edit(size: int) -> None:
        op = {"kind": "set_text", "id": "p1", "expected_text": "Revenue grew 4%.",
              "html": f'<span class="{"&{" * (size // 2)}">x</span>'}
        with pytest.raises(OutputHTMLValidationError, match="attribute_size"):
            apply_ops(DOCUMENT, [op])

    assert _growth(edit) < MAX_GROWTH and calls == []
