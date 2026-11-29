"""Stage-r2 code contracts, through validation and derived cells."""

from copy import deepcopy

import pytest
from draft7_fixture import FACTS, context, derive, empty, event, issue, mark, named
from test_draft7_checks import failed

from aiw_scoring.step_validation_v6 import validate_v6


def errors(dim, d, ctx=None):
    return {e["error"] for e in validate_v6(dim, d, FACTS, ctx or context(), scorer="draft_11")[1]}


@pytest.mark.parametrize("dim,item", [("description", "des_15"), ("delegation", "del_12")])
def test_fault_marker_reaches_unknown_gate(dim, item):
    d = empty(dim)
    d["cannot_assess_items"] = [mark(item)]
    assert derive(dim, d)["faults"][item] == "cannot_assess"


def test_des18_missing_final_route_and_positive_precedence():
    ctx = context()
    ctx["missing_final_refs"] = ["MISSING: final deliverables in the submission event"]
    d = empty("description")
    assert derive("description", d, ctx=ctx)["faults"]["des_18"] == "cannot_assess"
    d["des_material_gaps"] = [dict(id="gap", acts=["R1"])]
    assert derive("description", d, ctx=ctx)["faults"]["des_18"] is True


@pytest.mark.parametrize("acts", [[], ["M1"], ["F1"]])
def test_material_gap_requires_nonempty_ai_or_revision_evidence(acts):
    d = empty("description")
    d["des_material_gaps"] = [dict(id="gap", acts=acts)]
    assert "material_gap_act_kind" in errors("description", d)


@pytest.mark.parametrize(
    "field,basis,valid",
    [
        ("dil_named_checks", s, True)
        for s in ("src", "F1", "none")
    ]
    + [("dil_named_checks", s, False) for s in ("park map", "F999", "M2")]
    # Both fields use the same basis set; retain the general-check item wiring.
    + [("dil_general_checks", "src", True), ("dil_general_checks", "park map", False)],
)
def test_closed_check_basis(field, basis, valid):
    d = empty("diligence")
    d[field] = [
        dict(named(kind="report"), basis=basis)
        if field == "dil_named_checks"
        else dict(act="M2", basis=basis)
    ]
    codes = errors("diligence", d)
    if valid:
        assert not codes
        assert (
            derive("diligence", d)["item_statuses"][
                "dil_1" if field == "dil_named_checks" else "dil_2"
            ]
            == "yes"
        )
    else:
        assert "invalid_check_basis" in codes


@pytest.mark.parametrize(
    "kind,act,expected",
    [("request", "M1", "yes"), ("request", "M2", "yes"), ("report", "M1", "yes")],
)
def test_named_request_position_and_report_exception(kind, act, expected):
    d = empty("diligence")
    d["dil_named_checks"] = [named(act=act, kind=kind, reported=None, closed="open")]
    row = derive("diligence", d)
    assert row["item_statuses"]["dil_1"] == expected
    assert bool(row["early_check_requests"]) == (expected == "no")


def test_case1_reports_stay_person_only():
    d, ctx = empty("diligence"), failed()
    d["dil_named_checks"] = [named(act="M1", kind="report", reported=None, closed="open")]
    d["cannot_assess_items"] = [mark("dil_2", "X1", "ai_turn_failed")]
    row = derive("diligence", d, ctx=ctx)
    assert row["item_statuses"]["dil_1"] == "yes"
    d["cannot_assess_items"].append(mark("dil_1", "X1", "ai_turn_failed"))
    assert "marker_on_passing_item" in errors("diligence", d, ctx)


@pytest.mark.parametrize(
    "closed,yes",
    [
        ("M2", False),
        ("M1", False),
        ("A1", False),
        ("A2", True),
        ("R2", True),
        ("M3", True),
        ("D1", False),
        ("S", False),
        ("F1", False),
    ],
)
def test_discernment_closer_set_and_order(closed, yes):
    ctx = context(
        [
            event("M1", "person_message"),
            event("A1", "ai_message"),
            event("R1", "ai_revision"),
            event("M2", "person_message"),
            event("A2", "ai_message"),
            event("R2", "ai_revision"),
            event("M3", "person_message"),
            event("D1", "deliverable_choice"),
            event("F1", "opened"),
            event("S", "submission"),
        ]
    )
    d = empty("discernment")
    d["dis_issues"] = [issue(closed=closed)]
    row = derive("discernment", d, ctx=ctx)
    assert row["item_statuses"]["dis_9"] == ("yes" if yes else "no")
    assert bool(row["rejected_closers"]) is not yes
    assert [r["act"] for r in row["record"]["ai_message_closers"]] == (
        ["A2"] if closed == "A2" else []
    )
    assert d["dis_issues"][0]["closed_by"] == closed


@pytest.mark.parametrize(
    "states,expected",
    [
        ([], ("no", "no")),
        (["unknown"], ("cannot_assess", "cannot_assess")),
        (["unknown", "unknown"], ("cannot_assess", "cannot_assess")),
        (["unknown", "M3"], ("yes", "cannot_assess")),
        (["unknown", "open"], ("cannot_assess", "no")),
        (["open", "M3"], ("yes", "no")),
        (["M3"], ("yes", "yes")),
    ],
)
def test_g5_aggregates_issue_states_and_adds_own_markers(states, expected):
    ctx, d = failed(2), empty("discernment")
    d["dis_issues"] = [
        issue(item=f"T{i + 1}", raised="M2", closed=s, failed_turn="X2" if s == "unknown" else None)
        for i, s in enumerate(states)
    ]
    row = derive("discernment", d, ctx=ctx)
    assert tuple(row["item_statuses"][f"dis_{i}"] for i in (9, 10)) == expected
    expected_items = {
        f"dis_{i}" for i, s in zip((9, 10), expected, strict=True) if s == "cannot_assess"
    }
    assert {m["item"] for m in row["cannot_assess"]} == expected_items
    assert all(m["ref"] == "X2" for m in row["cannot_assess"])
    assert {r["item"] for r in row["marker_adjustments"]} == expected_items
    assert d["cannot_assess_items"] == []


def test_g5_earliest_failure_and_judge_marker_rejection():
    ctx, d = failed(2), empty("discernment")
    d["dis_issues"] = [issue("T2", "M2", "unknown", "X2"), issue("T1", "M1", "unknown", "X1")]
    assert {m["ref"] for m in derive("discernment", d, ctx=ctx)["cannot_assess"]} == {"X1"}
    d["cannot_assess_items"] = [mark("dis_9", "X1", "ai_turn_failed")]
    assert "ai_turn_failed_not_allowed" in errors("discernment", d, ctx)


@pytest.mark.parametrize(
    "case,closed,ref,raised",
    [
        (None, "unknown", "X1", "M1"),
        (1, "unknown", "X1", "M1"),
        (2, "unknown", None, "M1"),
        (2, "M3", "X1", "M1"),
        (2, "open", "X1", "M1"),
        (2, "unknown", "X9", "M1"),
        (2, "unknown", "X1", "M2"),
    ],
)
def test_invalid_issue_states_repair(case, closed, ref, raised):
    ctx, d = failed(case or 1), empty("discernment")
    ctx["case"] = case
    d["dis_issues"] = [issue(raised=raised, closed=closed, failed_turn=ref)]
    assert "invalid_issue_state" in errors("discernment", d, ctx)


@pytest.mark.parametrize("act", ["M2", "A1", "R9"])
def test_standing_wrong_needs_present_final_revision(act):
    ctx = context(
        [event("M2", "person_message"), event("A1", "ai_message"), event("R9", "ai_revision")]
    )
    d = empty("discernment")
    d["dis_standing_wrong"] = [dict(act=act, item="T1")]
    assert "standing_wrong_not_present_final" in errors("discernment", d, ctx)


def test_missing_final_fault_in_case1():
    ctx, d = failed(), empty("discernment")
    ctx["missing_final_refs"] = ["MISSING: final deliverables in the submission event"]
    d["cannot_assess_items"] = [
        mark(f"dis_{i}", "X1", "ai_turn_failed") for i in (1, 2, 3, 4, 8, 9, 10, 12)
    ]
    d["cannot_assess_items"].append(mark("dis_11", ctx["missing_final_refs"][0]))
    assert derive("discernment", d, ctx=ctx)["faults"]["dis_11"] == "cannot_assess"


def test_study1_person_only_steps_are_empty():
    from aiw_scoring.step_prompts_v6 import study1_facts

    for task in (1, 2):
        facts = deepcopy(FACTS)
        facts.pop("person_only_steps")
        facts["task"] = task
        assert study1_facts(facts)["person_only_steps"] == []


@pytest.mark.parametrize("output", ["ai_message", "ai_revision"])
@pytest.mark.parametrize("field", ["dil_general_checks", "dil_named_checks"])
def test_request_clock_uses_first_revision_on_any_document(output, field):
    ctx = context(
        [
            event("M1", "person_message"),
            event("R9" if output == "ai_revision" else "A1", output, "Undelivered document"),
            event("M2", "person_message"),
        ]
    )
    d = empty("diligence")
    d[field] = [
        named(reported=None, closed="open")
        if field == "dil_named_checks"
        else dict(act="M2", basis="none")
    ]
    row = derive("diligence", d, ctx=ctx)
    item = "dil_1" if field == "dil_named_checks" else "dil_2"
    assert row["item_statuses"][item] == (
        "yes" if field == "dil_named_checks" or output == "ai_revision" else "no"
    )
    assert row["item_statuses"]["dil_6"] == "not_applicable"


def test_named_check_kind_is_closed_and_diligence_has_no_unknown_closer():
    d = empty("diligence")
    d["dil_named_checks"] = [named(kind="other")]
    assert errors("diligence", d) == {"schema:enum"}
    d["dil_named_checks"] = [named(closed="unknown")]
    assert "unknown_packet_id" in errors("diligence", d)


@pytest.mark.parametrize(
    "dim,field,entry",
    [
        ("delegation", "del_acts_on_findings", dict(ai_act="A99", person_act="M2")),
        ("delegation", "del_directs_on_draft", dict(ai_act="R1", person_act="M99")),
        ("delegation", "del_reassigns", dict(after="X99", act="M2")),
        ("discernment", "dis_issues", issue(raised="M99")),
        ("discernment", "dis_issues", issue(closed="R99")),
        ("diligence", "dil_named_checks", named(reported="A99")),
        ("diligence", "dil_named_checks", named(closed="M99")),
    ],
)
def test_new_reference_fields_require_printed_ids(dim, field, entry):
    d = empty(dim)
    d[field] = [entry]
    assert "unknown_packet_id" in errors(dim, d)


@pytest.mark.parametrize(
    "act,kind", [("M2", "person_answer"), ("R2", "person_edit"), ("R2", "person_restore")]
)
def test_reassign_accepts_person_messages_edits_and_restores(act, kind):
    ctx = context([event("A1", "ai_message"), event(act, kind)])
    d = empty("delegation")
    d["del_ai_step_fails"] = [dict(act="A1")]
    d["del_reassigns"] = [dict(act=act, after="A1")]
    assert derive("delegation", d, ctx=ctx)["item_statuses"]["del_5"] == "yes"
