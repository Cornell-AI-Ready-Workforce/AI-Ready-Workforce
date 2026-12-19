"""The material converter (H34): goldens on the public examples and the mapping of each construct."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil

import pytest
import yaml

from app.content.candidate_workspace_identity import workspace_content_hash
from app.content.material_blocks import MaterialConversionError
from app.content.material_conversion import convert_material, converted_mode
from app.core.output_html import canonicalize_output, parse_output
from app.core.output_html_text import extract_output_text, render_output_markdown
from app.core.source_html import check_source_stamp, extract_source_text, render_source_text, validate_source_html
from scripts.convert_materials import convert_materials_dir

EXAMPLES = Path(__file__).resolve().parents[3] / "examples/assessments/mint-manifests"
GOLDEN = Path(__file__).parent / "fixtures/material_conversion"
SOURCE = {"candidate_visible": True, "artifact_type": "md"}
DRAFT = {**SOURCE, "deliverable": "memo", "deliverable_label": "Memo", "ai_draft": True}


def _files(directory: Path) -> dict[str, bytes]:
    return {str(path.relative_to(directory)): path.read_bytes() for path in sorted(directory.rglob("*")) if path.is_file()}


@pytest.mark.parametrize("example", ["generator-smoke", "deck-smoke", "html-formats-demo"])
def test_public_example_conversion_matches_its_golden_and_passes_the_contracts(example, tmp_path):
    authored = EXAMPLES / example / "materials"
    target = tmp_path / "materials"
    stamped = convert_materials_dir(authored, target)
    before, after = _files(authored), _files(target)
    changed = {path: body for path, body in after.items() if before[path] != body}
    golden = GOLDEN / example
    if os.environ.get("AIW_REGENERATE_GOLDENS") == "1":
        shutil.rmtree(golden, ignore_errors=True)
        for path, body in changed.items():
            (golden / path).parent.mkdir(parents=True, exist_ok=True)
            (golden / path).write_bytes(body)
    expected = _files(golden) if golden.exists() else {}
    assert changed == {path: body for path, body in expected.items() if before[path] != body}
    assert all(after[path] == body for path, body in expected.items())
    assert after.keys() == before.keys()
    sources = []
    for path in (path for path in changed if not path.endswith(".metadata.yaml")):
        body = (target / path).read_text(encoding="utf-8")
        metadata = yaml.safe_load((target / f"{path}.metadata.yaml").read_text(encoding="utf-8"))
        assert metadata["artifact_type"] == "html" and "presentation_type" not in metadata
        if metadata["content_mode"] == "source_html_v1":
            validate_source_html(body)
            check_source_stamp(body, metadata)
            assert 'data-profile="document"' in body or 'data-profile="email"' in body
            assert '<style' not in body
            assert "<script" not in body
            sources.append(target / path)
        else:
            assert canonicalize_output(body).decode("utf-8") == body
            if 'data-profile="deck"' not in body:
                assert '<style' not in body and ' style=' not in body and ' class=' not in body
    assert sorted(stamped) == sorted(sources)


@pytest.mark.parametrize(("material_id", "metadata"), [
    ("queue", {"candidate_visible": True, "artifact_type": "csv"}),
    ("rates", {"candidate_visible": True, "artifact_type": "json"}),
    ("notes", {"candidate_visible": True, "artifact_type": "txt"}),
    ("key", {"candidate_visible": False, "artifact_type": "md"}),
    ("ai_use_policy", SOURCE),
    ("dashboard", {"candidate_visible": True, "artifact_type": "html", "content_mode": "source_html_v1"}),
    ("memo", {**DRAFT, "artifact_type": "html", "content_mode": "output_html_v1"}),
], ids=["csv", "json", "txt", "reviewer-only", "ai-use-policy", "source", "output"])
def test_data_reviewer_policy_and_html_materials_keep_their_bytes(material_id, metadata):
    assert converted_mode(material_id, metadata) is None


@pytest.mark.parametrize("marker", ["full", " Summary "])
def test_a_scoring_access_marker_names_no_format_so_markdown_still_needs_conversion(marker):
    assert converted_mode("policy", {**SOURCE, "content_mode": marker}) == "source_html_v1"
    assert converted_mode("memo", {**DRAFT, "content_mode": marker}) == "output_html_v1"


def test_full_access_markdown_converts_to_a_format_that_scoring_reads_as_full():
    body, metadata = convert_material("policy", "inputs/policy.md", "# Policy\n\nText.\n", {**SOURCE, "content_mode": " FULL "})
    assert metadata["content_mode"] == "source_html_v1" and "<h1>Policy</h1>" in body


@pytest.mark.parametrize("marker", ["summary", " Summary "])
@pytest.mark.parametrize(("material_id", "metadata"), [("policy", SOURCE), ("memo", DRAFT)])
def test_summary_access_markdown_refuses_conversion_and_names_the_material(marker, material_id, metadata):
    # Conversion would replace the marker with the format, moving scoring access from summary to full.
    with pytest.raises(MaterialConversionError) as refused:
        convert_material(material_id, "inputs/x.md", "# X\n\nText.\n", {**metadata, "content_mode": marker})
    assert str(refused.value) == (
        f"material_conversion_summary_access:format_id_would_grant_full_access:{material_id}")


MARKDOWN = """# Policy

Intro with `code`, a [link](https://x.example) and <b>raw</b>.

- one
  - nested
- two

> quoted
> line

| A | B |
| --- | --- |
| 1 | **2** |

```
x = 1
y = 2
```

## Trailing
"""


def _main(body: str) -> str:
    return body[body.index("<main"):body.index("</main>") + 7]


def test_markdown_source_keeps_structure_and_shows_raw_html_as_text():
    body, metadata = convert_material("policy", "inputs/policy.md", MARKDOWN, SOURCE)
    # The source has no script, so the converter stamps it without a browser load.
    assert metadata == {**SOURCE, "artifact_type": "html", "content_mode": "source_html_v1",
                        "source_checked_sha256": workspace_content_hash(body)}
    assert "<title>Policy</title>" in body
    assert _main(body) == (
        '<main>\n<h1>Policy</h1>\n<p>Intro with code, a <a href="https://x.example">link</a> and '
        '&lt;b&gt;raw&lt;/b&gt;.</p>\n<ul><li>one<ul><li>nested</li></ul></li><li>two</li></ul>\n'
        '<blockquote><p>quoted line</p></blockquote>\n<table><thead><tr><th>A</th><th>B</th></tr></thead>'
        '<tbody><tr><td>1</td><td><strong>2</strong></td></tr></tbody></table>\n<p>x = 1<br>y = 2</p>\n'
        '<h2>Trailing</h2>\n</main>')


def test_markdown_draft_fills_the_document_template_with_ids_and_a_paragraph_after_each_bare_heading():
    body, metadata = convert_material("memo", "memo.md", MARKDOWN, DRAFT)
    assert metadata["content_mode"] == "output_html_v1" and "deliverable" in metadata
    assert body.startswith('<!DOCTYPE html>\n<html lang="en" data-doc-version="1" data-profile="document">')
    assert _main(body) == (
        '<main data-doc>\n<h1 data-id="h1">Policy</h1>\n<p data-id="p1">Intro with code, a '
        '<a href="https://x.example">link</a> and &lt;b&gt;raw&lt;/b&gt;.</p>\n<ul><li data-id="li1">one</li>'
        '<li data-id="li2">nested</li><li data-id="li3">two</li></ul>\n'
        '<blockquote data-id="q1">quoted line</blockquote>\n<table><thead><tr data-id="t1-head">'
        '<th data-id="t1-h1">A</th><th data-id="t1-h2">B</th></tr></thead><tbody><tr data-id="t1-r1">'
        '<td data-id="t1-r1c1">1</td><td data-id="t1-r1c2"><strong>2</strong></td></tr></tbody></table>\n'
        '<p data-id="p2">x = 1<br>y = 2</p>\n<h2 data-id="h2">Trailing</h2>\n<p data-id="p3"></p>\n</main>')


def test_markdown_email_draft_takes_its_fields_from_the_leading_lines():
    email = {**DRAFT, "presentation_type": "email"}
    body, _ = convert_material("reply", "reply.md", "To: Dana\n\nSubject: Q3\nDate: Monday\n\nHi *Dana*,\n", email)
    # The output email's date is system-owned, so the Date line has no field.
    assert render_output_markdown(extract_output_text(parse_output(body))) == "From: \nTo: Dana\nSubject: Q3\n\nHi Dana,"
    with pytest.raises(MaterialConversionError, match="^material_conversion_invalid:email_field_repeated:to:reply$"):
        convert_material("reply", "reply.md", "To: Dana\nTo: Lee\n\nHi", email)


def _document(presentation: str, *blocks: dict) -> str:
    return json.dumps({"schema_version": "document_v1", "presentation_type": presentation, "presentation": {},
                       "blocks": list(blocks)})


def _block(block_id: str, block_type: str, text: str = "", marks: tuple = (), **attributes) -> dict:
    return {"block_id": block_id, "text": text, "marks": list(marks), "block_type": block_type, "attributes": attributes}


STRUCTURED_DOCUMENT = _document(
    "document",
    _block("m1", "paragraph", "Can we ship Friday?\nOr Monday?",
           ({"type": "bold", "start_utf16": 0, "end_utf16": 11}, {"type": "italic", "start_utf16": 4, "end_utf16": 8})),
    _block("l1", "list_item", "Top", list_type="bullet", level=0),
    _block("l2", "list_item", "Child", list_type="ordered", level=1),
)
DOCUMENT = {"candidate_visible": True, "artifact_type": "document", "content_mode": "document_v1"}


def test_document_source_nests_marks_and_lists():
    body, _ = convert_material("plan", "plan.md", STRUCTURED_DOCUMENT, DOCUMENT)
    assert "<title>plan.md</title>" in body
    assert _main(body) == (
        "<main>\n<p><strong>Can <em>we s</em>hip"
        "</strong> Friday?<br>Or Monday?</p>\n<ul><li>Top<ol><li>Child</li></ol></li></ul>\n</main>")
    assert render_source_text(extract_source_text(body)).startswith("# plan.md\n\nCan we ship")


def test_document_draft_keeps_block_ids_and_gives_rows_ids():
    body, _ = convert_material("plan", "plan.md", STRUCTURED_DOCUMENT, {**DOCUMENT, "ai_draft": True})
    assert _main(body) == (
        '<main data-doc>\n<p data-id="m1"><strong>Can <em>we s</em>hip</strong> Friday?<br>Or Monday?</p>\n<ul><li data-id="l1">Top</li>'
        '<li data-id="l2">Child</li></ul>\n</main>')


def test_a_generated_id_never_takes_an_authored_id():
    memo = _document("document", _block("a", "heading", "Memo", level=1), _block("b", "heading", "Findings", level=2),
                     _block("p1", "paragraph", "Authored"))
    body, _ = convert_material("memo", "memo.md", memo, {**DOCUMENT, "ai_draft": True})
    assert _main(body) == ('<main data-doc>\n<h1 data-id="a">Memo</h1>\n<p data-id="p2"></p>\n<h2 data-id="b">Findings</h2>'
                           '\n<p data-id="p1">Authored</p>\n</main>')


def test_email_field_ids_go_around_an_authored_body_id():
    email = _document("email", _block("to-header", "email_header", "Dana", field="to"),
                      _block("to", "paragraph", "Body text"))
    body, _ = convert_material("reply", "reply.md", email, {**DOCUMENT, "ai_draft": True})
    assert '<p data-field="to" data-id="to-2">Dana</p>' in body and '<p data-id="to">Body text</p>' in body


def test_legacy_deck_converts_to_the_public_deck_example():
    deck = (Path(__file__).parents[1] / "fixtures/deck_v1/sample.html").read_text()
    body, metadata = convert_material("workforce_plan_template", "workforce_plan.html", deck, {
        **DRAFT, "artifact_type": "html", "content_mode": "deck_html_v1", "deliverable": "workforce_plan"})
    assert metadata["content_mode"] == "output_html_v1"
    assert body == (EXAMPLES / "deck-smoke/materials/attempt_1/templates/workforce_plan.html").read_text()


def test_generated_ids_fit_64_characters_with_collision_suffixes():
    from app.content.material_blocks import ElementIds

    ids = ElementIds([], reserved=["s" * 58 + "-notes"])
    assert ids.named("s" * 64, "-notes") == "s" * 56 + "-notes-2"
    assert ids.numbered("r" * 64, "c") == "r" * 62 + "c1"
    deck = (Path(__file__).parents[1] / "fixtures/deck_v1/sample.html").read_text()
    long_slides = deck.replace('data-id="s2"', f'data-id="{"a" * 64}"').replace('data-id="s4"', f'data-id="{"b" * 64}"')
    ids = [element.get("data-id") for element in parse_output(convert_material(
        "plan", "plan.html", long_slides, {"candidate_visible": True, "artifact_type": "html",
                                           "content_mode": "deck_html_v1"})[0]).iter() if element.get("data-id")]
    assert {"a" * 58 + "-notes", "b" * 59 + "-head", "b" * 61 + "-r1", "b" * 58 + "-notes"} <= set(ids)
    assert len(ids) == len(set(ids)) and max(map(len, ids)) == 64


def test_markdown_email_source_takes_its_title_from_the_subject():
    email = ("Subject: Q3 West\nDate: Monday\nTo: Regional leads\nFrom: Alex\n\n"
             "The flash report has West at **$1.25M**.\n")
    body, _ = convert_material("vp_email", "inputs/vp_email.md", email, {**SOURCE, "presentation_type": "email"})
    assert "<title>Q3 West</title>" in body
    assert 'data-profile="email"' in body
    assert _main(body) == ('<main>\n<header data-email><p data-field="from">Alex</p>'
                           '<p data-field="to">Regional leads</p><p data-field="date">Monday</p>'
                           '<p data-field="subject">Q3 West</p></header>\n<section data-body>\n'
                           '<p>The flash report has West at <strong>$1.25M</strong>.</p>\n</section>\n</main>')
    assert render_source_text(extract_source_text(body)) == (
        '# Q3 West\n\nFrom: Alex\n\nTo: Regional leads\n\nDate: Monday\n\nSubject: Q3 West\n\n'
        'The flash report has West at $1.25M.')


def test_document_email_source_uses_the_same_fields_and_keeps_cc_and_inline_values():
    email = _document('email', _block('s', 'email_header', 'Schedule', field='subject'),
                      _block('c', 'email_header', 'Review', field='cc'),
                      _block('f', 'email_header', 'Alex & team', field='from'),
                      _block('t', 'email_header', 'Team', field='to'),
                      _block('d', 'email_header', 'Monday', field='date'), _block('b', 'paragraph', 'Body.'))
    body, _ = convert_material('email', 'email.json', email, DOCUMENT)
    assert 'data-profile="email"' in body and '<p data-field="from">Alex &amp; team</p>' in body
    assert extract_source_text(body)['text'] == (
        'From: Alex & team\n\nTo: Team\n\nCc: Review\n\nDate: Monday\n\nSubject: Schedule\n\nBody.')


@pytest.mark.parametrize('email, rule, field', [
    ('To: Team\nSubject: Schedule\n\nBody.', 'source_email_field_missing', 'from'),
    ('From: Alex\nSubject: Schedule\n\nBody.', 'source_email_field_missing', 'to'),
    ('From: Alex\nTo: Team\n\nBody.', 'source_email_field_missing', 'subject'),
    ('', 'source_email_field_missing', 'from'),
    ('From: Alex\nTo: Team\nTo: Other\nSubject: Schedule\n\nBody.', 'source_email_field_repeated', 'to'),
    ('From: Alex\nTo: To: Team\nSubject: Schedule\n\nBody.', 'source_email_field_label', 'to'),
])
def test_source_email_converter_refuses_incomplete_or_invalid_headers(email, rule, field):
    with pytest.raises(MaterialConversionError, match=f'^material_conversion_invalid:{rule}:{field}:email$'):
        convert_material('email', 'email.md', email, {**SOURCE, 'presentation_type': 'email'})


def test_source_email_with_bcc_and_no_date_converts_and_reads_back_with_labels():
    email = 'Subject: Schedule\nBcc: Archive\nTo: Team\nFrom: Alex\n\nBody.'
    body, metadata = convert_material('email', 'email.md', email, {**SOURCE, 'presentation_type': 'email'})
    assert metadata['content_mode'] == 'source_html_v1'
    assert '<p data-field="bcc">Archive</p>' in body and 'data-field="date"' not in body
    assert extract_source_text(body)['text'] == 'From: Alex\n\nTo: Team\n\nBcc: Archive\n\nSubject: Schedule\n\nBody.'


@pytest.mark.parametrize(("content", "metadata", "rule"), [
    ("See ![chart](chart.png)", SOURCE, "material_conversion_unsupported:image:m"),
    ("- item\n\n      code in an item\n", DRAFT, "material_conversion_unsupported:list_item_block:m"),
    ("> # Heading in a quote\n", DRAFT, "material_conversion_unsupported:quote_block:m"),
    ("[relative](notes.md)", DRAFT, "material_conversion_invalid:link_href:m"),
    ("{", {**DOCUMENT, "ai_draft": True}, "material_conversion_invalid:document_json:m"),
], ids=["image", "list-item-block", "quote-block", "relative-link", "document-json"])
def test_constructs_without_a_faithful_mapping_are_refused(content, metadata, rule):
    with pytest.raises(MaterialConversionError) as refused:
        convert_material("m", "m.md", content, metadata)
    assert str(refused.value) == rule
