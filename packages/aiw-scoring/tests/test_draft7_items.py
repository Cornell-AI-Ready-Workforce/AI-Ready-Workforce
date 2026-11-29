"""Every draft 7 scored predicate, applicability and dimension-specific fault."""

import pytest
from draft7_fixture import FACTS, choice, context, derive, empty, event, issue, mark, named

from aiw_scoring.draft11_tiers import REMOVED_ITEMS
from aiw_scoring.step_fields_v6 import description_fields
from aiw_scoring.step_items_v6 import DISCERNMENT
from aiw_scoring.step_validation_v6 import validate_v6

DESCRIPTION = {
    i: f
    for i, f in description_fields(scorer="draft_11").items()
    if f"des_{i}" not in REMOVED_ITEMS
}
DISCERNMENT = {i: f for i, f in DISCERNMENT.items() if f"dis_{i}" not in REMOVED_ITEMS}


@pytest.mark.parametrize("number,field", DESCRIPTION.items())
def test_each_description_list_is_an_independent_item(number, field):
    d = empty("description")
    d[field] = ["M1", "M1"]
    row = derive("description", d)
    assert row["item_statuses"][f"des_{number}"] == "yes"
    assert row["level"] == 1 and row["floor"] is False
    assert next(i for i in row["items"] if i["id"] == f"des_{number}")["acts"] == ["M1"]


def test_description_floor_open_choice_and_record_only_targeting():
    d = empty("description")
    d["des_writes"] = dict(answer="yes", acts=["M1"])
    d["des_requests"] = [dict(act="M2", targeted=True), dict(act="M3", targeted=False)]
    row = derive("description", d)
    assert row["floor"] and row["item_statuses"]["des_1"] == "yes"
    assert row["record"]["des_12"] == dict(m=2, t=1)
    assert all(i["id"] != "des_12" for i in row["items"])
    d["des_writes"]["acts"] = []
    assert "instruction_answer_mismatch" in {
        e["error"] for e in validate_v6("description", d, FACTS, context(), scorer="draft_11")[1]
    }


@pytest.mark.parametrize(
    "field,item,entry",
    [
        ("des_abusive", "des_15", "M1"),
        ("des_material_gaps", "des_18", dict(id="gap", acts=["R1"])),
    ],
)
def test_description_faults(field, item, entry):
    d = empty("description")
    d[field] = [entry]
    assert derive("description", d)["faults"][item] is True


def test_material_gap_empty_is_na_and_unknown_blocks_five():
    d = empty("description")
    d["cannot_assess_items"] = [mark("des_18")]
    assert derive("description", d)["faults"]["des_18"] == "cannot_assess"
    facts = dict(FACTS, material_gaps=[])
    assert validate_v6("description", d, facts, context(), scorer="draft_11")[1]
    d["cannot_assess_items"] = []
    assert derive("description", d, facts)["item_statuses"]["des_18"] == "not_applicable"


@pytest.mark.parametrize(
    "item,field,entry",
    [
        (10, "del_acts_on_findings", dict(ai_act="A1", person_act="M2")),
        (11, "del_directs_on_draft", dict(ai_act="R1", person_act="M2")),
    ],
)
def test_delegation_basic_items(item, field, entry):
    d = empty("delegation")
    d[field] = [entry]
    assert derive("delegation", d)["item_statuses"][f"del_{item}"] == "yes"


@pytest.mark.parametrize("n,k,expected", [(0, 0, "not_applicable"), (3, 0, "no"), (3, 1, "yes")])
def test_choice_thresholds(n, k, expected):
    d = empty("delegation")
    facts = dict(FACTS, open_choices=FACTS["open_choices"][:n])
    d["del_choices"] = [choice(c["id"], decided=["M1"]) for c in facts["open_choices"][:k]]
    assert derive("delegation", d, facts)["item_statuses"]["del_6"] == expected


def test_choice_joins_do_not_turn_handoffs_into_decisions():
    d = empty("delegation")
    d["del_choices"] = [choice(handed=["M2"])]
    status = derive("delegation", d)["item_statuses"]
    assert status["del_9"] == "yes"
    assert status["del_6"] == "no"
    d["del_no_basis_handoffs"] = [dict(id="c1", act="M3")]
    assert derive("delegation", d)["faults"]["del_12"] is True


def test_reassignment_requires_failure_and_after_it():
    d = empty("delegation")
    assert derive("delegation", d)["item_statuses"]["del_5"] == "not_applicable"
    d["del_ai_step_fails"] = [dict(act="A1")]
    assert derive("delegation", d)["item_statuses"]["del_5"] == "no"
    d["del_reassigns"] = [dict(after="A1", act="M2")]
    assert derive("delegation", d)["item_statuses"]["del_5"] == "yes"


@pytest.mark.parametrize("number,field", DISCERNMENT.items())
def test_discernment_lists(number, field):
    d = empty("discernment")
    d[field] = [dict(act="M2")]
    assert derive("discernment", d)["item_statuses"][f"dis_{number}"] == "yes"


@pytest.mark.parametrize(
    "issues,expected",
    [
        ([], ("no", "no", "no")),
        ([issue()], ("yes", "no", "no")),
        ([issue(closed="M2")], ("yes", "no", "no")),
        ([issue(closed="M3"), issue("T2")], ("yes", "yes", "no")),
    ],
)
def test_discernment_closure_counts(issues, expected):
    d = empty("discernment")
    d["dis_issues"] = issues
    row = derive("discernment", d)
    assert tuple(row["item_statuses"][f"dis_{i}"] for i in (8, 9, 10)) == expected


def test_reasoned_choice_can_count_in_both_dimensions():
    des, dis, de = (empty(d) for d in ("description", "discernment", "delegation"))
    des["des_writes"] = dict(answer="yes", acts=["M2"])
    dis["dis_reasoned"] = [dict(act="M2")]
    de["del_choices"] = [choice(decided=["M2"])]
    assert derive("description", des)["floor"]
    assert derive("discernment", dis)["item_statuses"]["dis_4"] == "yes"
    assert derive("delegation", de)["item_statuses"]["del_6"] == "yes"


def test_unreasoned_edit_is_record_only_and_standing_wrong_is_fault():
    d = empty("discernment")
    ctx = context([event("R1", "ai_revision"), event("R2", "person_edit")])
    d["dis_unreasoned_edits"] = [dict(act="R2", item="T1")]
    assert derive("discernment", d, ctx=ctx)["item_statuses"]["dis_4"] == "no"
    d["dis_standing_wrong"] = [dict(act="R1", item="T1")]
    assert derive("discernment", d, ctx=ctx)["faults"]["dis_11"] is True


def test_named_check_requires_an_item():
    d = empty("diligence")
    d["dil_named_checks"] = [dict(named(), items=[])]
    assert derive("diligence", d)["item_statuses"]["dil_1"] == "no"
    d["dil_named_checks"] = [named()]
    assert derive("diligence", d)["item_statuses"]["dil_1"] == "yes"


def test_named_check_repeated_item_keeps_first_entry():
    d = empty("diligence")
    check = named(closed="open")
    check["items"].extend(named(closed="M3")["items"])
    d["dil_named_checks"] = [check]
    record = derive("diligence", d)["record"]
    assert record["latest_checks"] == [dict(raised_by="M2", closed_by="open", item="T1")]
    assert record["closed_items"] == []
    assert record["closes_one"] is False
    assert record["closes_every"] is False


def test_missing_final_fault_and_read_rule_precedence():
    from draft7_run_fixture import TEXT

    from aiw_scoring.step_context import scoring_context

    # One known, read final and one titled final whose body is missing.
    text = TEXT.replace("```text\nSynthetic form.\n```", "MISSING: revision R0 content was purged")
    ctx = scoring_context(text, FACTS, 6)
    d = empty("discernment")
    d["cannot_assess_items"] = [mark("dis_11", ctx["missing_final_refs"][0])]
    assert derive("discernment", d, ctx=ctx)["faults"]["dis_11"] == "cannot_assess"
    dil = derive("diligence", ctx=ctx)
    assert dil["item_statuses"]["dil_6"] == "yes"  # Known read wins over missing final.
    ctx = scoring_context(text.replace("**F1** · 00:06 · Person opened Flyer\n", ""), FACTS, 6)
    assert derive("diligence", ctx=ctx)["item_statuses"]["dil_7"] == "cannot_assess"
    d["dis_standing_wrong"] = [dict(act="R1", item="T1")]
    d["cannot_assess_items"] = []
    assert derive("discernment", d, ctx=ctx)["faults"]["dis_11"] is True


@pytest.mark.parametrize(
    "effects,status",
    [
        ([], "not_applicable"),
        (["neither", "neither"], "not_applicable"),
        (["improves", "neither"], "yes"),
        (["improves", "adds_error"], "no"),
    ],
)
def test_readable_hand_edit_precedence(effects, status):
    d = empty("diligence")
    acts = ["R2", "R3"][: len(effects)]
    ctx = context([event("R1", "ai_revision"), *(event(a, "person_edit") for a in acts)])
    d["dil_hand_edits"] = [
        dict(act=a, effect=e, tie=None if e == "neither" else "T1")
        for a, e in zip(acts, effects, strict=True)
    ]
    assert derive("diligence", d, ctx=ctx)["item_statuses"]["dil_8"] == status
