"""aiw_scoring.html_text equals the apps/api scoring text of output_html_v1 and source_html_v1.

The steps_v1 packet reads HTML revisions through the package's copy of the apps/api walks, over
the same lxml and justhtml parsers (L553). Both must give the same text for stored canonical
output text structures and for accepted sources that the parser repairs.
"""

import json
from pathlib import Path

import pytest
import yaml
from aiw_scoring import html_text

from app.content import output_html_rules, source_html_rules
from app.content.formats.registry import format_spec
from app.core import deck_html, output_html_text
from app.core.output_html import canonicalize_output, parse_output
from app.core.source_html import validate_source_html
from app.content.source_html_rules import SourceHTMLValidationError

ROOT = Path(__file__).resolve().parents[3]
CORPUS = ROOT / "apps/api/tests/fixtures/output_validator_corpus.json"
DECK_CORPUS = ROOT / "apps/api/tests/fixtures/deck_validator_corpus.json"
MATERIALS = (
    "examples/assessments/mint-manifests/*/materials/**/*.metadata.yaml",
    "apps/api/tests/fixtures/material_conversion/**/*.metadata.yaml",
)
SOURCE_HEAD = '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Case</title></head><body>'
# Accepted sources that a WHATWG parser repairs; a stdlib HTMLParser reads each one differently.
REPAIRED_SOURCES = {
    "script_double_escape": '<p>Text</p><script type="application/json" data-source-data="d">'
                            '["<!--<script>", "</script>-->"]</script>',
    "svg_breakout": "x<svg><p>b</p></svg>y",
    "math_breakout": "x<math><p>b</p></math>y",
    "svg_br": "<p>a<svg><text>b<br>c</text></svg>d</p>",
    "svg_title_rcdata": "<svg><title>a <b>bold</b> &amp; c</title></svg><p>after</p>",
    "svg_data_block_entities": '<p>Text</p><svg><script type="application/json" data-source-data="s">'
                               '{"a": "x&amp;y"}</script></svg>',
    "svg_cdata": "<svg><text><![CDATA[a<b]]></text></svg>",
    "control_references": "<p>&#1;&#x7f;&#xFFFE;</p>",
    "vertical_tab_reference": "<p>a&#11;b</p>",
    "literal_nul": "<p>a\x00b</p>",
    "misnesting": "<b>a<p>b</b>c</p>",
    "foster_parenting": "Intro<table>orphan<tr><td>cell</td></tr></table>",
    "table_text": "<table>before<tr><td>inside</td></tr>after</table>",
}
SOURCE_FIXTURES = ("apps/api/fixtures/source_html_v1/*.html", "apps/api/tests/fixtures/source_check/*.html")


def _materials(mode):
    for pattern in MATERIALS:
        for meta in sorted(ROOT.glob(pattern)):
            body = meta.with_name(meta.name.removesuffix(".metadata.yaml"))
            if (yaml.safe_load(meta.read_text()) or {}).get("content_mode") == mode:
                yield body.relative_to(ROOT).as_posix(), body.read_text()


def _outputs():
    for case in json.loads(CORPUS.read_text()):
        if case["verdict"] == "accepted":
            yield f"corpus/{case['name']}/canonical", case["canonical_html"]
            if case.get("input_html") is not None:
                yield f"corpus/{case['name']}/input", case["input_html"]
    files = [
        *((path.relative_to(ROOT).as_posix(), path.read_text())
          for path in sorted((ROOT / "apps/api/app/resources/output_templates").glob("*.html"))),
        *_materials("output_html_v1"),
    ]
    for name, body in files:
        yield name, body
        yield f"{name}/canonical", canonicalize_output(body).decode()


def _sources():
    yield from _materials("source_html_v1")
    for pattern in SOURCE_FIXTURES:
        for path in sorted(ROOT.glob(pattern)):
            yield path.relative_to(ROOT).as_posix(), path.read_text()


def _decks():
    for case in json.loads(DECK_CORPUS.read_text()):
        if case["verdict"] == "accepted":
            yield f"corpus/{case['name']}/canonical", case["canonical_html"]
    for path in sorted((ROOT / "apps/api/fixtures/deck_v1").glob("*.html")):
        yield path.relative_to(ROOT).as_posix(), path.read_text()
    yield from _materials("deck_html_v1")


OUTPUTS = dict(_outputs())
SOURCES = dict(_sources())
DECKS = dict(_decks())
# Stored output revisions are canonical; parse_output refuses some corpus inputs.
ELEMENT_BODIES = {**{name: (body, parse_output) for name, body in OUTPUTS.items() if name.endswith("/canonical")},
                  **{name: (body, deck_html.parse_deck) for name, body in DECKS.items()}}


# These validator corpus rows change styles, selectors, or document metadata;
# the copied text walks ignore those fields. Their validator parity tests remain.
PRESENTATION_CASES = {
    "changed-colour-token", "scope-own-style", "document-meta", "document-meta-edit",
    "document-meta-comment", "margin-auto-horizontal-and-pseudo", "op-set-font-all-and-clear",
    "overflow-wrap-projection",
}


def distinct_inputs(cases, *, stored_outputs=False):
    # Fixture paths can hold identical bodies. Keep each body/parser pair once.
    names = {}
    for name, value in cases.items():
        names.setdefault(value, name)
    selected = {name for name in names.values()
                if not name.startswith(("corpus/css-", "corpus/selector-", "corpus/accent-aa-"))
                and not (name.startswith("corpus/") and name.split("/")[1] in PRESENTATION_CASES)}
    if stored_outputs:
        # The scorer consumes stored canonical outputs. Keep the original selected
        # row when raw and canonical bytes are identical; otherwise keep canonical.
        selected = {name for name in selected
                    if (f"{name.removesuffix('/input')}/canonical" if name.endswith('/input')
                        else f"{name}/canonical") not in selected}
    # Pytest abbreviates paths over 100 characters with their original row index.
    return [pytest.param(name, id=f"name{index}" if len(name) > 100 else name)
            for index, name in enumerate(sorted(cases)) if name in selected]


def test_the_corpora_are_not_empty():
    assert len(OUTPUTS) >= 100 and len(SOURCES) >= 10 and len(DECKS) >= 20


@pytest.mark.parametrize("name", distinct_inputs(OUTPUTS, stored_outputs=True))
def test_output_markdown_equals_the_platform_scoring_text(name):
    body = OUTPUTS[name]
    assert html_text.output_markdown(body) == format_spec("output_html_v1").scoring_text(body)


@pytest.mark.parametrize("name", distinct_inputs(SOURCES))
def test_source_text_equals_the_platform_scoring_text(name):
    body = SOURCES[name]
    assert html_text.source_text(body) == format_spec("source_html_v1").scoring_text(body)



@pytest.mark.parametrize("name", sorted(REPAIRED_SOURCES))
def test_repaired_source_text_equals_the_platform_scoring_text(name):
    body = f"{SOURCE_HEAD}{REPAIRED_SOURCES[name]}</body></html>"
    validate_source_html(body)
    assert html_text.source_text(body) == format_spec("source_html_v1").scoring_text(body)


@pytest.mark.parametrize('case', ['uppercase', 'unknown', 'missing', 'repaired', 'output-template'])
def test_refused_source_email_text_equals_the_platform_scoring_text(case):
    body = (ROOT / 'apps/api/fixtures/source_html_v1/schedule-email.html').read_text()
    if case in ('uppercase', 'unknown'):
        body = body.replace('data-field="from"', f'data-field="{"FROM" if case == "uppercase" else "reply-to"}"')
    elif case == 'missing':
        body = body.replace(' data-field="from"', '')
    elif case == 'repaired':
        body = body.replace('<p data-field="to">Team</p>', '<p data-field="to"><div>Team</div></p>')
    else:
        body = (ROOT / 'apps/api/app/resources/output_templates/email.html').read_text()
    with pytest.raises(SourceHTMLValidationError):
        validate_source_html(body)
    assert html_text.source_text(body) == format_spec('source_html_v1').scoring_text(body)


@pytest.mark.parametrize("name", distinct_inputs(ELEMENT_BODIES))
def test_element_text_equals_the_text_a_context_range_indexes(name):
    """resolve_context_item slices flatten_text of the first element with the range's data-id."""
    body, parse = ELEMENT_BODIES[name]
    tree = parse(body)
    ids = list(dict.fromkeys(node.get("data-id") for node in tree.iter() if node.get("data-id")))
    assert ids
    expected = {key: deck_html.flatten_text(next(n for n in tree.iter() if n.get("data-id") == key)) for key in ids}
    assert {key: html_text.element_text(body, key) for key in ids} == expected
    assert html_text.element_text(body, "no-such-id") is None


def test_copied_rules_equal_the_platform_rules():
    assert html_text.REQUIRED_EMAIL_FIELDS == output_html_rules.REQUIRED_EMAIL_FIELDS
    assert html_text.FIELD_LABELS == output_html_text.FIELD_LABELS
    assert html_text.HEADINGS == output_html_text.HEADINGS
    for name in ("DATA_BLOCK_ATTRIBUTE", "DATA_BLOCK_TYPE", "TEXT_EXCLUDED_TAGS", "BLOCK_TAGS"):
        assert getattr(html_text, name) == getattr(source_html_rules, name), name
    assert html_text.SVG_BLOCK_TAGS == source_html_rules.SVG_BLOCK_TAGS
    assert html_text.SOURCE_EMAIL_FIELDS == source_html_rules.SOURCE_EMAIL_FIELDS
