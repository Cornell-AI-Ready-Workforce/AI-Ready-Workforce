"""L436 file timing from synthetic packets and generated scorer context."""

from copy import deepcopy

import pytest
from draft7_fixture import FACTS, context, empty, event, packet

from aiw_scoring.rating_packet import parse_packet
from aiw_scoring.step_context import scoring_context
from aiw_scoring.step_context_contract_v6 import validate_context
from aiw_scoring.step_context_v6 import packet_code_facts_v6
from aiw_scoring.step_join_v6 import corrected_answer
from aiw_scoring.step_scorer_start import StartRefusal


def test_context_uses_later_file_boundary_between_outputs():
    ctx = context(
        [
            event("R1", "ai_revision", doc="Flyer"),
            event("M1", "person_message", body="Revise the Flyer."),
            event("M2", "person_message", body="Write the Form."),
            event("R2", "ai_revision", doc="Form"),
        ]
    )
    timing = ctx["code_facts"].get("before_output_by_act", {})
    assert timing.get("M1") is False
    assert timing.get("M2") is True
    assert ctx["code_facts"]["first_output_by_file"] == {"Flyer": "R1", "Form": "R2"}
    validate_context("synthetic", ctx, FACTS, scorer="draft_11")


@pytest.mark.parametrize("body", ["Write it.", "Write the Flyer and Form."])
@pytest.mark.parametrize(
    "position,expected", [("before", True), ("between", True), ("after", False)]
)
def test_no_file_or_both_files_use_unwritten_boundary(body, position, expected):
    from aiw_scoring.step_timing_v11 import file_timing

    entries = [event("R1", "ai_revision", doc="Flyer"), event("R2", "ai_revision", doc="Form")]
    entries.insert(
        {"before": 0, "between": 1, "after": 2}[position], event("M1", "person_message", body=body)
    )
    assert file_timing(packet(entries))["before_output_by_act"]["M1"] is expected


@pytest.mark.parametrize("kind", ["person_message", "person_answer"])
def test_open_document_does_not_override_unnamed_message(kind):
    from aiw_scoring.step_timing_v11 import file_timing

    entries = [
        event("R1", "ai_revision", doc="Flyer"),
        event("M1", kind, doc="Flyer", body="Include the date."),
        event("R2", "ai_revision", doc="Form"),
    ]
    assert file_timing(packet(entries))["before_output_by_act"]["M1"] is True


def test_aliases_and_file_edits_use_the_same_identity():
    from aiw_scoring.step_timing_v11 import file_timing

    parsed = packet(
        [
            event("R1", "ai_revision", doc="Invitation.pdf"),
            event("M1", "person_message", body="Revise the FLYER."),
            event("M2", "person_message", body="Update invitation.pdf."),
            event("R2", "person_edit", doc="Form"),
            event("R3", "ai_revision", doc="Form"),
        ]
    )
    parsed["final"][0]["title"] = "Invitation.pdf"
    parsed["starting"] = [dict(id="R0", title="Invitation.pdf")]
    result = file_timing(parsed)
    assert result["first_output_by_file"] == {"Invitation.pdf": "R1", "Form": "R3"}
    assert result["before_output_by_act"] == {
        "R0": True,
        "R1": False,
        "M1": False,
        "M2": False,
        "R2": True,
        "R3": False,
    }


@pytest.mark.parametrize(
    "final",
    [
        "### Flyer: Spring flyer, final revision R3 `a`\n\n### Registration form\nNot submitted.\n",
        "MISSING: final deliverables in the submission event\n",
    ],
    ids=["unsubmitted_slot", "missing_final"],
)
def test_unresolved_labels_follow_unnamed_messages_after_all_outputs(final):
    text = (
        "## Brief\nDeliverables: Flyer; Registration form.\n\n"
        "## Starting deliverables\n\n"
        "**R1** · Spring flyer · starting template · `a`\n\n"
        "**R2** · Sign-up form · starting template · `b`\n\n"
        "## Trace\n\n"
        "**R3** · 00:00 · AI revision · Spring flyer · version 1 · `a`\n\n"
        "**R4** · 00:01 · AI revision · Sign-up form · version 1 · `b`\n\n"
        "**M1** · 00:02 · Person message\n```text\nAdd the date.\n```\n\n"
        "**M2** · 00:03 · Person message\n```text\nUpdate the Registration form.\n```\n\n"
        "## Final deliverables\n\n" + final
    )
    ctx = scoring_context(text, FACTS, 6)
    assert ctx["code_facts"]["first_output_by_file"] == {
        "Spring flyer": "R3",
        "Sign-up form": "R4",
    }
    for act in ("M1", "M2"):
        assert ctx["code_facts"]["before_output_by_act"][act] is False

    description = empty("description")
    description.update(des_new_content=["M1", "M2"], des_specific_requirements=[])
    corrected, _ = corrected_answer("description", description, ctx, scorer="draft_11")
    assert corrected["des_new_content"] == []
    discernment = empty("discernment")
    acts = [dict(act="M1"), dict(act="M2")]
    discernment.update(dis_fixes_form=acts, dis_content_changes=acts)
    corrected, _ = corrected_answer("discernment", discernment, ctx, scorer="draft_11")
    assert corrected["dis_fixes_form"] == acts
    assert corrected["dis_content_changes"] == acts


@pytest.mark.parametrize(
    "act,label",
    [
        ("D1", "Person chose Flyer as the Flyer, showing R1"),
        ("D1", "Person cleared the Flyer"),
        ("F1", "Person added Flyer to the chat, showing R1"),
    ],
)
def test_named_file_events_keep_their_target_between_outputs(act, label):
    from aiw_scoring.step_timing_v11 import file_timing

    parsed = parse_packet(
        "## Brief\nDeliverables: Flyer; Form.\n\n## Trace\n\n"
        "**R1** · 00:00 · AI revision · Flyer · version 1 · `a`\n\n"
        f"**{act}** · 00:01 · {label}\n\n"
        "**R2** · 00:02 · AI revision · Form · version 1 · `b`\n"
    )
    assert file_timing(parsed)["before_output_by_act"][act] is False


def test_never_written_file_stays_before_output_and_post_submission_revision_is_ignored():
    from aiw_scoring.step_timing_v11 import file_timing

    parsed = packet(
        [
            event("R1", "ai_revision"),
            event("M1", "person_message", body="Write the Form."),
            event("M2", "person_message", body="Finish both."),
            event("S", "submission"),
            event("R2", "ai_revision", doc="Form"),
        ]
    )
    result = file_timing(parsed)
    assert result["first_output_by_file"]["Form"] is None
    assert result["before_output_by_act"]["M1"] is True
    assert result["before_output_by_act"]["M2"] is True


def test_unresolved_brief_labels_do_not_create_files_without_ai_revisions():
    from aiw_scoring.step_timing_v11 import file_timing

    parsed = parse_packet(
        "## Brief\nDeliverables: File A; File B.\n\n## Trace\n\n"
        "**A1** · 00:00 · AI message\n\n**M1** · 00:01 · Person message\n"
        "```text\nWrite File A.\n```\n"
    )
    result = file_timing(parsed)
    assert result["first_output_by_file"] == {"(unnamed file)": None}
    assert result["before_output_by_act"]["M1"] is True


def test_unnamed_single_file_packet_retains_known_output_order():
    from aiw_scoring.step_timing_v11 import file_timing

    parsed = parse_packet(
        "## Trace\n\n**R1** · 00:00 · AI revision\n\n**M1** · 00:01 · Person message\n"
    )
    assert file_timing(parsed)["before_output_by_act"]["M1"] is False


def test_unnamed_revision_with_multiple_known_files_cannot_supply_timing():
    from aiw_scoring.step_timing_v11 import file_timing

    parsed = packet([event("R1", "ai_revision", doc=None)])
    with pytest.raises(ValueError, match="draft11_output_file_missing"):
        file_timing(parsed)


@pytest.mark.parametrize("file_count", [1, 2])
def test_missing_revision_title_uses_only_a_single_known_file(file_count):
    from aiw_scoring.step_timing_v11 import file_timing

    parsed = packet(
        [
            event("R1", "ai_revision", doc="MISSING: document 1234"),
            event("M1", "person_message", body="Add the date."),
        ]
    )
    parsed["final"] = parsed["final"][:file_count]
    if file_count == 2:
        with pytest.raises(ValueError, match="^draft11_output_file_missing$"):
            file_timing(parsed)
    else:
        result = file_timing(parsed)
        assert result["first_output_by_file"] == {"Flyer": "R1"}
        assert result["before_output_by_act"]["M1"] is False


@pytest.mark.parametrize(
    "field", ["first_output_by_file", "before_output_by_act", "after_output_by_act"]
)
def test_preflight_rejects_missing_draft11_timing_maps(field):
    ctx = context()
    ctx["code_facts"].pop(field, None)
    with pytest.raises(StartRefusal, match=field):
        validate_context("synthetic", ctx, FACTS, scorer="draft_11")


@pytest.mark.parametrize("field", ["before_output_by_act", "after_output_by_act"])
def test_preflight_rejects_missing_or_malformed_act_timing(field):
    ctx = context()
    ctx["code_facts"].setdefault(field, {}).pop("M1", None)
    with pytest.raises(StartRefusal, match=field):
        validate_context("synthetic", ctx, FACTS, scorer="draft_11")
    ctx["code_facts"][field]["M1"] = 1
    with pytest.raises(StartRefusal, match=field):
        validate_context("synthetic", ctx, FACTS, scorer="draft_11")


def test_historical_context_shape_does_not_gain_draft11_fields():
    ctx = context()
    ctx["code_facts"] = packet_code_facts_v6(packet(), FACTS, timing=False)
    original = deepcopy(ctx)
    assert "before_output_by_act" not in ctx["code_facts"]
    assert "after_output_by_act" not in ctx["code_facts"]
    assert "first_output_by_file" not in ctx["code_facts"]
    validate_context("synthetic", ctx, FACTS, scorer="draft_10")
    assert ctx == original
