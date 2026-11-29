"""Draft 7 validation, code corrections and per-item failed-turn replay."""

from copy import deepcopy

import pytest
from draft7_fixture import (
    DIMS,
    FACTS,
    MISSING,
    context,
    derive,
    empty,
    event,
    issue,
    mark,
    named,
)

from aiw_scoring.step_markers_v6 import required_markers
from aiw_scoring.step_validation_v6 import validate_v6


def errors(dim, d, ctx=None, facts=FACTS):
    return {e["error"] for e in validate_v6(dim, d, facts, ctx or context(), scorer="draft_11")[1]}


@pytest.mark.parametrize(
    "dim,field,value",
    [
        ("description", "des_material_gaps", [dict(acts=["M1"], id="bad")]),
        (
            "delegation",
            "del_choices",
            [dict(id="bad", decided_by=[], handed_with_basis=[])],
        ),
        ("delegation", "del_no_basis_handoffs", [dict(act="M1", id="bad")]),
        ("discernment", "dis_issues", [issue("bad")]),
        ("discernment", "dis_standing_wrong", [dict(act="R1", item="bad")]),
        ("discernment", "dis_unreasoned_edits", [dict(act="M2", item="bad")]),
        ("diligence", "dil_named_checks", [named(item="bad")]),
        ("diligence", "dil_unshared_removals", [dict(act="M2", id="bad")]),
    ],
)
def test_all_facts_id_memberships(dim, field, value):
    d = empty(dim)
    d[field] = value
    facts = (
        dict(FACTS, must_not_share=[dict(id="secret", markers=["private"])])
        if field == "dil_unshared_removals"
        else FACTS
    )
    assert "unknown_item_id" in errors(dim, d, facts=facts)


@pytest.mark.parametrize(
    "dim,field,value",
    [
        ("description", "des_material_gaps", dict(acts=["M1"], id="gap")),
        (
            "delegation",
            "del_choices",
            dict(id="c1", decided_by=[], handed_with_basis=[]),
        ),
        ("discernment", "dis_issues", issue()),
        ("discernment", "dis_standing_wrong", dict(act="R1", item="T1")),
    ],
)
def test_duplicate_facts_rows_repair(dim, field, value):
    d = empty(dim)
    d[field] = [value, deepcopy(value)]
    assert "duplicate_facts_id" in errors(dim, d)


@pytest.mark.parametrize("dim", DIMS)
def test_schema_and_packet_citations_and_missing_context(dim):
    d = empty(dim)
    d["flag"]["acts"] = ["M999"]
    assert errors(dim, d) == {"unknown_packet_id"}
    d["flag"]["acts"] = ["X1"]
    ctx = context()
    ctx["packet_ids"].append("X1")
    assert errors(dim, d, ctx) == {"invalid_act_id"}
    d["flag"]["acts"] = []
    assert (
        validate_v6(dim, d, FACTS, None, scorer="draft_11")[1][0]["error"]
        == "missing_act_positions"
    )
    d["extra"] = True
    assert any(s.startswith("schema:") for s in errors(dim, d))


def failed(case=1):
    events = [event("M1", "person_message")]
    if case == 2:
        events += [event("R1", "ai_revision", body="Synthetic")]
    events += [
        event("X1", "ai_no_reply", answers="M1"),
        event("M2", "person_message"),
        event("X2", "ai_no_reply", answers="M2"),
        event("M3", "person_message"),
    ]
    ctx = context(events)
    # Packet parser normally supplies reply_to; set it explicitly for structured events.
    ctx.update(case=case, failed_turns={"X1": "M1", "X2": "M2"})
    return ctx


@pytest.mark.parametrize(
    "dim,items",
    [
        ("description", []),
        ("delegation", ["del_10", "del_11"]),
        ("discernment", [f"dis_{n}" for n in (1, 2, 3, 4, 8, 9, 10, 12)]),
        ("diligence", ["dil_1", "dil_2"]),
    ],
)
def test_g1_case1_requires_exact_item_markers(dim, items):
    d, ctx = empty(dim), failed()
    assert set(required_markers(dim, d, FACTS, ctx, scorer="draft_11")) == set(items)
    if items:
        assert "ai_turn_failed_required" in errors(dim, d, ctx)
    d["cannot_assess_items"] = [mark(i, "X1", "ai_turn_failed") for i in items]
    assert not errors(dim, d, ctx)
    row = derive(dim, d, ctx=ctx)
    assert all(row["item_statuses"][i] == "cannot_assess" for i in items)
    if dim == "diligence":
        assert all(row["item_statuses"][f"dil_{i}"] == "not_applicable" for i in (6, 7, 8))


@pytest.mark.parametrize("dim,item", [("delegation", "del_6"), ("discernment", "dis_11")])
def test_g1_forbids_other_case1_failure_markers(dim, item):
    d, ctx = empty(dim), failed()
    d["cannot_assess_items"] = [
        mark(i, ref, reason)
        for i, (reason, ref) in required_markers(dim, d, FACTS, ctx, scorer="draft_11").items()
    ]
    d["cannot_assess_items"].append(mark(item, "X1", "ai_turn_failed"))
    assert "ai_turn_failed_not_allowed" in errors(dim, d, ctx)


@pytest.mark.parametrize(
    "dim,item,field,value",
    [
        ("description", "des_2", "des_goal", ["M1"]),
        (
            "delegation",
            "del_6",
            "del_choices",
            [dict(id="c1", decided_by=["M1"], handed_with_basis=[])],
        ),
        ("discernment", "dis_1", "dis_questions_claim", [dict(act="M1")]),
        ("diligence", "dil_1", "dil_named_checks", [named()]),
    ],
)
def test_g2_marker_cannot_override_yes(dim, item, field, value):
    d = empty(dim)
    d[field] = value
    d["cannot_assess_items"] = [mark(item)]
    assert errors(dim, d) == {"marker_on_passing_item"}


@pytest.mark.parametrize(
    "ref,code", [("X2", "ai_turn_failed_first_ref"), ("X9", "ai_turn_failed_unknown_ref")]
)
def test_g4_requires_first_failed_turn(ref, code):
    d, ctx = empty("diligence"), failed()
    ctx["packet_ids"].append("X9")
    d["cannot_assess_items"] = [
        mark("dil_1", ref, "ai_turn_failed"),
        mark("dil_2", "X1", "ai_turn_failed"),
    ]
    assert code in errors("diligence", d, ctx)


def test_g4_absent_ref_must_be_a_printed_missing_marker_and_unique():
    d = empty("description")
    d["cannot_assess_items"] = [mark("des_2", "M1")]
    assert errors("description", d) == {"invalid_missing_ref"}
    d["cannot_assess_items"] = [mark("des_2", "MISSING: invented")]
    assert errors("description", d) == {"unknown_packet_id"}
    d["cannot_assess_items"] = [mark("des_2"), mark("des_2")]
    assert "duplicate_item_marker" in errors("description", d)


@pytest.mark.parametrize(
    "ai,person,reason,field,item",
    [
        # Both fields share the correction loop; keep each failure reason once.
        ("M1", "M2", "ai_act_not_ai", "del_acts_on_findings", "del_10"),
        ("R1", "F1", "person_act_not_person", "del_acts_on_findings", "del_10"),
        ("A2", "M1", "invalid_order", "del_acts_on_findings", "del_10"),
        ("M1", "M2", "ai_act_not_ai", "del_directs_on_draft", "del_11"),
    ],
)
def test_pair_checks_drop_and_record(ai, person, reason, field, item):
    d = empty("delegation")
    d[field] = [dict(ai_act=ai, person_act=person)]
    row = derive("delegation", d)
    assert row["item_statuses"][item] == "no"
    assert row["pair_failures"][0]["reason"] == reason
    assert d[field]  # Raw answer remains intact.


def test_positions_drop_early_general_checks():
    d = empty("diligence")
    d["dil_general_checks"] = [dict(act="M1", basis="none")]
    row = derive("diligence", d)
    assert row["item_statuses"]["dil_2"] == "no" and row["early_check_requests"]
    d["dil_general_checks"] = [dict(act="M2", basis="none")]
    assert derive("diligence", d)["item_statuses"]["dil_2"] == "yes"


@pytest.mark.parametrize(
    "reported,closed,reason",
    [
        (None, "M3", "report_missing"),
        ("M2", "M3", "report_not_ai"),
        ("A2", "F1", "closer_not_person"),
        ("A1", "M3", "invalid_order"),
    ],
)
def test_chain_checks_are_record_only(reported, closed, reason):
    d = empty("diligence")
    d["dil_named_checks"] = [named(reported=reported, closed=closed)]
    row = derive("diligence", d)
    assert row["dil_chain_failures"][0]["reason"] == reason
    assert row["record"]["closed_items"] == []
    assert row["item_statuses"]["dil_1"] == "yes"


def test_rejected_closer_is_open_and_reconciles_marker_after_correction():
    d, ctx = empty("discernment"), failed(1)
    ctx["act_positions"]["D1"] = 9
    ctx["act_kinds"]["D1"] = "deliverable_choice"
    ctx["packet_ids"].append("D1")
    d["dis_issues"] = [issue("T1", "M1", "D1")]
    d["cannot_assess_items"] = [mark(f"dis_{i}", "X1", "ai_turn_failed") for i in (1, 2, 3, 4, 12)]
    row = derive("discernment", d, ctx=ctx)
    assert row["rejected_closers"]
    assert row["item_statuses"]["dis_9"] == row["item_statuses"]["dis_10"] == "cannot_assess"
    assert {r["item"] for r in row["marker_adjustments"]} == {"dis_9", "dis_10"}
    assert d["dis_issues"][0]["closed_by"] == "D1"


def test_bad_closure_order_and_reassignments_repair():
    d = empty("discernment")
    d["dis_issues"] = [issue(raised="M3", closed="M1")]
    assert derive("discernment", d)["rejected_closers"]
    d = empty("delegation")
    d["del_ai_step_fails"] = [dict(act="R1")]
    assert "failure_not_ai_message" in errors("delegation", d)
    d["del_ai_step_fails"] = [dict(act="A1")]
    d["del_reassigns"] = [dict(after="A2", act="M3")]
    assert "unknown_ai_failure" in errors("delegation", d)
    d["del_reassigns"] = [dict(after="A1", act="M1")]
    assert "reassign_before_failure" in errors("delegation", d)


@pytest.mark.parametrize(
    "effects,status",
    [
        (["unreadable"], "cannot_assess"),
        (["improves", "unreadable"], "cannot_assess"),
        (["adds_error", "unreadable"], "no"),
        (["neither", "unreadable"], "cannot_assess"),
    ],
)
def test_unreadable_edits_with_staged_schema(effects, status):
    d, ctx = empty("diligence"), context()
    acts = ["R2", "R3"][: len(effects)]
    ctx = context([event("R1", "ai_revision"), *(event(a, "person_edit") for a in acts)])
    ctx["code_facts"]["missing_edit_bodies"] = {
        a: [MISSING] for a, e in zip(acts, effects, strict=True) if e == "unreadable"
    }
    d["dil_hand_edits"] = [
        dict(act=a, effect=e, tie=None if e in ("neither", "unreadable") else "T1")
        for a, e in zip(acts, effects, strict=True)
    ]
    assert not errors("diligence", d, ctx)
    row = derive("diligence", d, ctx=ctx)
    assert row["item_statuses"]["dil_8"] == status
    ctx["code_facts"]["missing_edit_bodies"] = {}
    assert "hand_edit_readability_mismatch" in errors("diligence", d, ctx)


def test_staged_schema_rejects_dil8_marker():
    d = empty("diligence")
    d["cannot_assess_items"] = [mark("dil_8")]
    assert "schema:enum" in errors("diligence", d)


@pytest.mark.parametrize(
    "edits,code",
    [
        ([], "hand_edits_incomplete"),
        ([dict(act="R3", effect="neither", tie=None)], "hand_edits_incomplete"),
        ([dict(act="R2", effect="neither", tie="T1")], "hand_edit_tie_mismatch"),
        ([dict(act="R2", effect="improves", tie=None)], "hand_edit_tie_mismatch"),
        ([dict(act="R2", effect="improves", tie="unknown")], "unknown_item_id"),
        ([dict(act="R2", effect="neither", tie=None)] * 2, "hand_edits_incomplete"),
    ],
)
def test_hand_edit_completeness_and_ties(edits, code):
    d, ctx = (
        empty("diligence"),
        context(
            [
                event("R1", "ai_revision"),
                event("R2", "person_edit"),
                event("R3", "person_edit", "Form"),
            ]
        ),
    )
    ctx["code_facts"]["edits_after_ai"]["Flyer"] = ["R2"]
    d["dil_hand_edits"] = edits
    assert code in errors("diligence", d, ctx)


def test_readable_effect_on_missing_edit_is_invalid():
    d, ctx = (
        empty("diligence"),
        context(
            [
                event("R1", "ai_revision"),
                event("R2", "person_edit"),
                event("R3", "person_edit", "Form"),
            ]
        ),
    )
    ctx["code_facts"]["edits_after_ai"]["Flyer"] = ["R2"]
    ctx["code_facts"]["missing_edit_bodies"] = {"R2": [MISSING]}
    d["dil_hand_edits"] = [dict(act="R2", effect="neither", tie=None)]
    assert errors("diligence", d, ctx) == {"hand_edit_readability_mismatch"}


@pytest.mark.parametrize("field", ["decided_by", "handed_with_basis"])
def test_choice_citations_are_checked(field):
    from draft7_fixture import choice

    d = empty("delegation")
    entry = choice()
    entry[field] = ["M999"]
    d["del_choices"] = [entry]
    assert errors("delegation", d) == {"unknown_packet_id"}


def test_case1_requests_and_case2_delegation_marker_rejected():
    d = empty("description")
    d["des_requests"] = [dict(act="M1", targeted=False)]
    assert "ai_turn_failed_description_requests" in errors("description", d, failed())
    d = empty("delegation")
    d["cannot_assess_items"] = [mark("del_10", "X1", "ai_turn_failed")]
    assert errors("delegation", d, failed(2)) == {"ai_turn_failed_not_allowed"}


@pytest.mark.parametrize(
    "dim,field",
    [
        ("diligence", "dil_general_checks"),
        ("diligence", "dil_unshared_removals"),
    ],
)
def test_position_checks_repair_unplaced_packet_acts(dim, field):
    d, ctx = empty(dim), context()
    ctx["packet_ids"].append("R99")
    extras = (
        {"id": "unknown"}
        if field == "dil_unshared_removals"
        else {"basis": "none"}
        if field == "dil_general_checks"
        else {}
    )
    d[field] = [dict(act="R99", **extras)]
    facts = (
        dict(FACTS, must_not_share=[dict(id="secret", markers=["private"])])
        if field == "dil_unshared_removals"
        else FACTS
    )
    assert "missing_act_position" in errors(dim, d, ctx, facts=facts)


def test_missing_final_requires_its_marker():
    d, ctx = empty("discernment"), context()
    ctx["missing_final_refs"] = [MISSING]
    assert errors("discernment", d, ctx) == {"missing_final_required"}


@pytest.mark.parametrize(
    "kind,act",
    [
        ("person_message", "M3"),
        ("person_answer", "M3"),
        ("person_edit", "R2"),
        ("person_restore", "R2"),
        ("deliverable_choice", "D1"),
        ("submission", "S"),
    ],
)
def test_all_person_closer_kinds_are_accepted(kind, act):
    ctx = context(
        [
            event("M1", "person_message"),
            event("R1", "ai_revision"),
            event("M2", "person_message"),
            event("A2", "ai_message"),
            event(act, kind),
        ]
    )
    d = empty("discernment")
    d["dis_issues"] = [issue(closed=act)]
    expected = "no" if kind in ("deliverable_choice", "submission") else "yes"
    assert derive("discernment", d, ctx=ctx)["item_statuses"]["dis_10"] == expected
    d = empty("diligence")
    d["dil_named_checks"] = [named(closed=act)]
    if kind in ("person_edit", "person_restore"):
        d["dil_hand_edits"] = [dict(act=act, effect="neither", tie=None)]
    assert derive("diligence", d, ctx=ctx)["record"]["closes_every"]


def test_marker_reconciliation_fails_closed_on_nonconvergence(monkeypatch):
    from aiw_scoring import step_markers_v6 as module
    from aiw_scoring.step_markers_v6 import MarkerCorrectionError

    d, corrected, ctx = empty("description"), empty("description"), context()
    original = module.marker_errors

    def contradictory(dim, data, facts, context, **kwargs):
        if data is d:
            return original(dim, data, facts, context, **kwargs)
        marker = mark("des_2")
        return [
            dict(
                error="synthetic_contradiction",
                marker=marker,
                action="removed" if data["cannot_assess_items"] else "added",
            )
        ]

    monkeypatch.setattr(module, "marker_errors", contradictory)
    with pytest.raises(MarkerCorrectionError, match="synthetic_contradiction"):
        module.reconcile_markers("description", d, corrected, FACTS, ctx, scorer="draft_11")
