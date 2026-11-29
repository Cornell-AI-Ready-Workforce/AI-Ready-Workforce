"""output_html_v1 and source_html_v1 in the format registry and its downstream readers."""

from __future__ import annotations

import pytest

from app.content.formats import FormatError, canonical_write, format_spec, resolve_format
from app.content.formats.refusals import assistant_write_code
from app.core.output_html import canonicalize_output, parse_output
from app.core.output_html_text import extract_output_text, render_output_markdown
from app.core.source_html import extract_source_text, render_source_markdown, render_source_text
from html_format_helpers import API_ROOT, DOCUMENT, EMAIL, SOURCE, TEMPLATES, template

OUTPUT = {"content_mode": "output_html_v1"}
SOURCE_MODE = {"content_mode": "source_html_v1"}


def test_output_write_stores_canonical_html_and_refuses_with_rule_and_location():
    noncanonical = DOCUMENT.replace('data-id="p1"', "data-id='p1'")
    content, format_id = canonical_write(noncanonical, OUTPUT)
    assert (content, format_id) == (DOCUMENT, "output_html_v1")
    invalid = DOCUMENT.replace('<p data-id="p1">', '<p data-id="p1" style="color:red">')
    with pytest.raises(FormatError) as refused:
        canonical_write(invalid, OUTPUT)
    assert str(refused.value) == "output_html_invalid:color_literal"
    assert assistant_write_code(refused.value) == "output_contract_violation:color_literal; element_id=p1"


def test_source_write_keeps_authored_bytes_and_refuses_static_check_failures():
    assert canonical_write(SOURCE, SOURCE_MODE) == (SOURCE, "source_html_v1")
    with pytest.raises(FormatError, match="^source_html_invalid:source_forbidden_element$"):
        canonical_write(SOURCE.replace("</body>", "<iframe></iframe></body>"), SOURCE_MODE)


# Registry projection wiring is shared; parser corpora retain email and deck bodies.
@pytest.mark.parametrize("body", [DOCUMENT], ids=["document"])
def test_output_projections_read_html_and_every_other_surface_reads_markdown(body):
    spec = resolve_format({"artifact_type": "html", "title": "out.html"}, {"content": body, "metadata": OUTPUT})
    markdown = render_output_markdown(extract_output_text(parse_output(body)))
    assert spec.format_id == "output_html_v1" and spec.save_shapes == {"output_transaction_v1"}
    assert spec.read_text(body) == body
    for projection in ("grep_text", "submission_markdown", "scoring_text", "material_scoring_text", "feedback_evidence_text",
                       "document_text", "segment_text", "preview_text"):
        assert getattr(spec, projection)(body) == markdown, projection
    assert spec.employer_view(body) == (markdown, {}, None, False)


def test_source_projections_are_plain_except_where_markdown_renders():
    spec = format_spec("source_html_v1")
    # This source has Markdown syntax in its text, so the two renderings differ.
    body = (API_ROOT / "fixtures/source_html_v1/fwd-q3-west-from-dana.html").read_text()
    projection = extract_source_text(body)
    plain, markdown = render_source_text(projection), render_source_markdown(projection)
    assert not spec.save_shapes and plain != markdown
    for name in ("read_text", "grep_text", "scoring_text", "material_scoring_text", "feedback_evidence_text", "document_text",
                 "segment_text", "preview_text"):
        assert getattr(spec, name)(body) == plain, name
    assert spec.submission_markdown(body) == markdown
    assert spec.employer_view(body) == (markdown, {}, None, False)


def test_stored_formats_keep_their_material_bytes_in_scoring():
    deck = (API_ROOT.parents[1] / "examples/assessments/mint-manifests/deck-smoke/materials/attempt_1/templates/"
            "workforce_plan.html").read_text()
    assert format_spec("deck_html_v1").material_scoring_text(deck) == deck
    for format_id in ("text", "csv", "json", "workbook", "html_text", "binary", "document_v1"):
        assert format_spec(format_id).material_scoring_text(DOCUMENT) == DOCUMENT, format_id


def test_candidate_source_contents_read_source_material_as_its_text():
    from uuid import UUID

    from app.content.material_conversion import convert_material
    from app.projections.scoring_input import candidate_capability_manifest, candidate_source_contents
    from app.schemas.source_packs import SourcePackMaterial
    from app.services.instrument_snapshot import _material_snapshot

    body, metadata = convert_material("rooms", "Room guide", "Hall Alpha capacity **18** people.\n",
                                      {"candidate_visible": True, "artifact_type": "md", "path": "sources/rooms.md"})
    text = render_source_text(extract_source_text(body))
    source = {"id": "rooms", "title": "Room guide", "content": body, "metadata": metadata}

    pack_id = UUID(int=5)
    snapshot = {"snapshot_version": "1.1", "task_family": {}, "variant": {}, "task_prompt": "", "rubric": {},
                "pack": {"id": str(pack_id), "materials": [_material_snapshot(pack_id, SourcePackMaterial(**source))]},
                "flow_config": {}, "attempt": {}, "simulation_spec": {"materials": []}, "session_scoring_policy": {}}
    manifest = candidate_capability_manifest(snapshot, workspace_runtime="candidate_workspace",
                                             direct_edit_capability_version="1.0")
    assert candidate_source_contents(snapshot, manifest) == {"sources/rooms.md": text}


@pytest.mark.parametrize("mode", ["output_html_v1", "source_html_v1"])
def test_purged_body_submits_an_empty_section_like_other_formats(mode):
    from app.services.cowork_brief import SelectedCoworkDeliverable, render_cowork_submission

    purged = SelectedCoworkDeliverable(key="plan", label="Plan", artifact_id="a", artifact_title="plan.html",
                                       revision_id="r", content_hash="h", content=None, format=mode)
    assert render_cowork_submission([purged]) == "## Deliverable: Plan\n\n### Artifact: plan.html\n\n"


@pytest.mark.parametrize(("stored", "recovered"), [
    (DOCUMENT.replace("</head>", "<style>p{color:red}</style></head>"), "# Recovery plan\n\nRevenue grew 4%."),
    ("not html at all", ""),
], ids=["literal-colour", "no-structure"])
def test_invalid_stored_output_is_flagged_for_employers_with_its_text_only(stored, recovered):
    markdown, content_json, content_html, unrenderable = format_spec("output_html_v1").employer_view(stored)
    assert (content_json, content_html, unrenderable) == ({}, None, True)
    assert markdown == recovered


@pytest.mark.parametrize("profile", ["document", "email", "deck"])
def test_approved_templates_validate_as_their_profile(profile):
    body = (TEMPLATES / f"{profile}.html").read_bytes()
    root = parse_output(body)
    assert root.get("data-profile") == profile
    # Canonical serialization changes only the final newline, so the packaged bytes stay as approved.
    assert canonicalize_output(body) + b"\n" == body


def test_templates_are_package_data():
    from importlib.resources import files

    packaged = files("app") / "resources/output_templates"
    assert sorted(item.name for item in packaged.iterdir()) == ["deck.html", "document.html", "email.html"]
    assert (packaged / "email.html").read_text() == template("email")


# Mode normalization precedes the same two-marker membership check.
@pytest.mark.parametrize("mode", [" Output_HTML_v1 ", " Source_HTML_v1 "])
def test_scoring_access_treats_new_format_markers_as_full(mode):
    from app.projections.scoring_input import _candidate_content_mode

    assert _candidate_content_mode({"metadata": {"content_mode": mode}, "content": "x"}, artifact_type="csv") == "full"


def test_job_error_code_keeps_format_unknown():
    from app.content.formats import FormatUnknownError
    from app.services.job_errors import job_error_code

    assert job_error_code(FormatUnknownError()) == "format_unknown"


@pytest.mark.parametrize(("mode", "body", "expected"), [
    ("output_html_v1", EMAIL, "From: Dana\nTo: Lee"),
    ("source_html_v1", SOURCE, "# Q3 regional sales dashboard"),
])
def test_audit_packet_deliverable_text_is_the_submitted_markdown(mode, body, expected):
    from scripts.build_audit_packet import revision_text

    text = revision_text({"content": body, "metadata": {"content_mode": mode}})
    assert text == format_spec(mode).submission_markdown(body) and text.startswith(expected)
    assert revision_text({"content": None, "content_purged_at": "2026-11-01", "metadata": {"content_mode": mode}}) is None


@pytest.mark.parametrize(("rule", "message"), [
    ("last_row", "A table needs at least one row. Edit the row instead of deleting it."),
    ("element_scope", "The assistant’s change edits text outside the part you selected. Ask again about that part only."),
    ("control_character", "This change contains hidden control characters. Delete the pasted text and type it instead."),
    ("op_count", "This change is too large to save at once. Save in smaller steps."),
    ("file_size", "The file is larger than the allowed size of 1 MB. Shorten the text."),
    ("unknown_element", "The part you changed is no longer in the file. Cancel the change and try again."),
    # Rules typing cannot trigger take the generic message, even with a deck sentence (owner decision).
    ("forbidden_element", "This change can’t be saved. Cancel it and try again."),
])
def test_output_refusal_messages_follow_the_design_table(rule, message):
    from app.content.formats.refusals import output_refusal_message

    assert output_refusal_message(rule) == message


_TITLE_EDIT = {"kind": "set_text", "id": "title", "expected_text": "Recovery plan", "html": "Recovery plan (final)"}


@pytest.mark.parametrize(("ops", "rule"), [
    # Pasted text often carries a zero-width space.
    ([{**_TITLE_EDIT, "html": "Recovery\u200bplan"}], "control_character"),
    # More than 200 edits in one save.
    ([_TITLE_EDIT] * 201, "op_count"),
])
def test_candidate_typing_reaches_the_rules_beyond_the_listed_ones(ops, rule):
    from app.content.output_html_rules import OutputHTMLValidationError
    from app.core.output_html_operations import apply_ops

    with pytest.raises(OutputHTMLValidationError) as refused:
        apply_ops(DOCUMENT, ops)
    assert refused.value.rule == rule
