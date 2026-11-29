"""Gate N1 and missing-event regressions using only invented packet text."""

import pytest
from draft7_fixture import FACTS, derive, empty, mark, named
from draft7_run_fixture import TEXT
from test_packets import event as packet_event
from test_packets import render, trace, turn_event

from aiw_scoring.step_context import scoring_context

MISSING_FINAL = "MISSING: final deliverables in the submission event"


def finals(text):
    return TEXT.split("## Final deliverables")[0] + "## Final deliverables\n" + text


def document_packet(missing_title=True):
    synthetic = trace(
        packet_event(
            "changeset_applied",
            3,
            changeset_id="change",
            revisions=[dict(artifact_id="plan", revision_id="cccc")],
        ),
        packet_event(
            "workspace_artifact_opened",
            4,
            artifact_id="plan",
            revision_id="cccc",
            title="Plan",
            trigger="candidate",
        ),
        turn_event("assistant_turn_completed", 5),
    )
    synthetic.changesets["change"] = dict(note="Synthetic change.")
    synthetic.revisions["cccc"] = dict(
        revision_id="cccc",
        artifact_id="plan",
        creation_reason="ai_generated",
        content="Synthetic revised plan.",
        parent_revision_id="bbbb",
        revision_number=2,
    )
    synthetic.events[-1]["payload"]["workspace_deliverables"][0]["revision_id"] = "cccc"
    if missing_title:
        del synthetic.artifacts["plan"]
    return render(synthetic)[0]


@pytest.mark.parametrize("unsubmitted", ["Form", "both"])
def test_not_submitted_is_no_document(unsubmitted):
    final = "### Form\nNot submitted.\n"
    if unsubmitted == "both":
        final = "### Flyer\nNot submitted.\n" + final
    else:
        final = TEXT.split("## Final deliverables\n")[1].split("### Form:")[0] + final
    ctx = scoring_context(finals(final), FACTS, 6)
    row = derive("diligence", ctx=ctx)
    code = row["code_facts"]
    assert not code["changed_by_ai"]["Form"]
    assert code["reads_after"]["Form"] == code["edits_after_ai"]["Form"] == []
    assert all(
        row["item_statuses"][f"dil_{i}"] == ("yes" if unsubmitted == "Form" else "not_applicable")
        for i in (6, 7)
    )


@pytest.mark.parametrize("final", [MISSING_FINAL, "missing_document"])
def test_missing_titles_are_session_unknowns_without_trace_guess(final):
    # A choice event is available; it must not become a substitute title.
    if final == "missing_document":
        known = derive("diligence", ctx=scoring_context(document_packet(False), FACTS, 6))
        assert [known["item_statuses"][f"dil_{i}"] for i in (6, 7, 8)] == [
            "yes",
            "yes",
            "not_applicable",
        ]
    text = document_packet() if final == "missing_document" else finals(final)
    text = text.replace("**S**", "**D1** · 00:06 · Person chose Flyer as the Flyer\n**S**")
    ctx = scoring_context(text, FACTS, 6)
    row = derive("diligence", ctx=ctx)
    assert ctx["code_facts"]["diligence_unknown_reasons"] == ["missing_deliverable_title"]
    assert all(row["item_statuses"][f"dil_{i}"] == "cannot_assess" for i in (6, 7, 8))
    assert all(
        "missing_deliverable_title" in item["reason_codes"]
        for item in row["items"]
        if item["id"] in ("dil_6", "dil_7", "dil_8")
    )
    assert not any(ctx["code_facts"]["changed_by_ai"].values())
    des = empty("description")
    des["des_writes"] = dict(answer="yes", acts=["M1"])
    assert derive("description", des, ctx=ctx)["floor"] is True


@pytest.mark.parametrize("failed", [False, True])
@pytest.mark.parametrize("missing_event", [False, True])
def test_missing_title_keeps_not_applicable_without_ai_revision(failed, missing_event):
    text = finals(MISSING_FINAL)
    text = text[: text.index("**R1**")] + text[text.index("**M2**") :]
    d = empty("diligence")
    if failed:
        text = text.replace(
            "**S**",
            "**X1** · 00:06 · AI did not reply to M3 (turn failed after 1 s; "
            "no later AI turn completed)\n**S**",
        )
        d["cannot_assess_items"] = [mark(f"dil_{i}", "X1", "ai_turn_failed") for i in (1, 2)]
    if missing_event:
        text = text.replace("## Trace\n", "## Trace\nMISSING: trace event for revision synthetic\n")
    ctx = scoring_context(text, FACTS, 6)
    assert ctx["code_facts"]["first_output"] is None
    assert (ctx["case"] == 1) is failed
    row = derive("diligence", d, ctx=ctx)
    for item in row["items"]:
        if item["id"] in ("dil_6", "dil_7", "dil_8"):
            assert item["status"] == ("cannot_assess" if missing_event else "not_applicable")
            if missing_event:
                assert "missing_edit_events" in item["reason_codes"]
            else:
                assert "reason_codes" not in item


@pytest.mark.parametrize("missing", ["slot", "title"])
def test_missing_title_keeps_any_read_but_not_every_read(missing):
    if missing == "slot":
        final = TEXT.split("## Final deliverables\n")[1].split("### Form:")[0] + MISSING_FINAL
        text = finals(final)
    else:
        text = TEXT.replace("### Form: Form,", "### Form: MISSING: document synthetic,")
    ctx = scoring_context(text, FACTS, 6)
    assert ctx["code_facts"]["unknown_deliverable_titles"] == ["Form"]
    assert ctx["code_facts"]["changed_by_ai"] == {"Flyer": True, "Form": False}
    row = derive("diligence", ctx=ctx)
    for item in row["items"]:
        if item["id"] == "dil_6":
            assert item["status"] == "yes"
            assert item["acts"] == ["F1"]
            assert "reason_codes" not in item
        elif item["id"] == "dil_7":
            assert item["status"] == "cannot_assess"
            assert item["reason_codes"] == ["missing_deliverable_title"]
    assert row["item_statuses"]["dil_8"] == "cannot_assess"


@pytest.mark.parametrize("effect", ["adds_error", "improves", "neither", "unreadable"])
@pytest.mark.parametrize("missing_event", [False, True])
def test_missing_title_edit_precedence_and_missing_event_override(effect, missing_event):
    text = finals(MISSING_FINAL).replace(
        "**S**",
        "**R2** · 00:06 · Person edit saved · Flyer · version 2 · "
        "`00000000-0000-4000-8000-000000000004`\n"
        + (
            "MISSING: revision 00000000-0000-4000-8000-000000000004 content was purged\n"
            if effect == "unreadable"
            else "```text\nSynthetic edit.\n```\n"
        )
        + "**S**",
    )
    if missing_event:
        text = text.replace("## Trace\n", "## Trace\nMISSING: trace event for revision synthetic\n")
    d = empty("diligence")
    d["dil_hand_edits"] = [
        dict(act="R2", effect=effect, tie="T1" if effect in ("improves", "adds_error") else None)
    ]
    row = derive("diligence", d, ctx=scoring_context(text, FACTS, 6))
    for item in row["items"]:
        if item["id"] not in ("dil_6", "dil_7", "dil_8"):
            continue
        if item["id"] == "dil_8" and effect == "adds_error" and not missing_event:
            assert item["status"] == "no"
            assert "reason_codes" not in item
        else:
            assert item["status"] == "cannot_assess"
            assert "missing_deliverable_title" in item["reason_codes"]
            assert ("missing_edit_events" in item["reason_codes"]) is missing_event


def test_missing_final_fault_uses_real_header_packet():
    ctx = scoring_context(finals(MISSING_FINAL), FACTS, 6)
    d = empty("discernment")
    d["cannot_assess_items"] = [mark("dis_11", MISSING_FINAL)]
    assert derive("discernment", d, ctx=ctx)["faults"]["dis_11"] == "cannot_assess"


def test_missing_edit_event_after_submission_is_unknown():
    # packets.py emits unplaced revisions after S, despite their earlier timestamps.
    text = TEXT.replace(
        "## Final deliverables",
        "MISSING: trace event for revision 00000000-0000-4000-8000-000000000004\n\n"
        "**R2** · 00:05 · Revision (candidate_edit) · Flyer · version 2 · "
        "`00000000-0000-4000-8000-000000000004`\n```text\nSynthetic edit.\n```\n"
        "## Final deliverables",
    )
    ctx = scoring_context(text, FACTS, 6)
    row = derive("diligence", ctx=ctx)
    assert all(row["item_statuses"][f"dil_{i}"] == "cannot_assess" for i in (6, 7, 8))
    assert "missing_edit_events" in row["items"][-1]["reason_codes"]


def test_unknown_title_does_not_reject_an_explicitly_missing_edit_body():
    text = finals(MISSING_FINAL).replace(
        "**S**",
        "**R2** · 00:06 · Person edit saved · Flyer · version 2 · "
        "`00000000-0000-4000-8000-000000000004`\n"
        "MISSING: revision 00000000-0000-4000-8000-000000000004 content was purged\n**S**",
    )
    ctx, d = scoring_context(text, FACTS, 6), empty("diligence")
    d["dil_hand_edits"] = [dict(act="R2", effect="unreadable", tie=None)]
    d["dil_named_checks"] = [named()]
    row = derive("diligence", d, ctx=ctx)
    assert row["item_statuses"]["dil_1"] == "yes"
    assert row["item_statuses"]["dil_8"] == "cannot_assess"


def test_missing_event_before_first_trace_entry_is_not_lost():
    text = TEXT.replace("## Trace\n", "## Trace\nMISSING: trace event for revision synthetic\n")
    row = derive("diligence", ctx=scoring_context(text, FACTS, 6))
    assert all(row["item_statuses"][f"dil_{i}"] == "cannot_assess" for i in (6, 7, 8))


def test_untitled_final_outside_brief_list_is_still_a_session_problem():
    text = TEXT + document_packet().split("## Final deliverables\n")[1]
    row = derive("diligence", ctx=scoring_context(text, FACTS, 6))
    assert row["code_facts"]["unknown_deliverable_titles"] == ["Plan"]
    assert row["item_statuses"]["dil_8"] == "cannot_assess"
