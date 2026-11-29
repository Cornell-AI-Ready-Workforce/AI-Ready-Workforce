"""F03: AI and platform acts cannot earn a person's item."""

import pytest
from draft7_fixture import FACTS, choice, context, empty, issue, named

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


PERSON_LISTS = [
    *(
        ("description", f)
        for f in (*DESCRIPTION.values(), "des_abusive", "des_writes", "des_requests")
    ),
    *(
        ("delegation", f)
        for f in (
            "del_reassigns",
            "del_no_basis_handoffs",
            "decided_by",
            "handed_with_basis",
        )
    ),
    *(
        ("discernment", f)
        for f in (
            *DISCERNMENT.values(),
            "dis_content_changes",
            "dis_issues",
            "dis_unreasoned_edits",
        )
    ),
    *(
        ("diligence", f)
        for f in (
            "dil_named_checks",
            "dil_general_checks",
            "dil_unshared_removals",
            "dil_hand_edits",
        )
    ),
]


def with_act(dim, field, act):
    d = empty(dim)
    if field in (*DESCRIPTION.values(), "des_abusive"):
        d[field] = [act]
    elif field == "des_writes":
        d[field] = dict(answer="yes", acts=[act])
    elif field == "des_requests":
        d[field] = [dict(act=act, targeted=False)]
    elif field in ("decided_by", "handed_with_basis"):
        row = choice()
        row[field] = [act]
        d["del_choices"] = [row]
    elif field == "del_reassigns":
        d["del_ai_step_fails"] = [dict(act="A1")]
        d[field] = [dict(act=act, after="A1")]
    elif field == "del_no_basis_handoffs":
        d[field] = [dict(act=act, id="c1")]
    elif field == "dis_issues":
        d[field] = [issue(raised=act)]
    elif field == "dis_unreasoned_edits":
        d[field] = [dict(act=act, item="T1")]
    elif field == "dil_named_checks":
        d[field] = [named(act=act, kind="report", reported=None, closed="open")]
    elif field == "dil_general_checks":
        d[field] = [dict(act=act, basis="none")]
    elif field == "dil_unshared_removals":
        d[field] = [dict(act=act, id="secret")]
    elif field == "dil_hand_edits":
        d[field] = [dict(act=act, effect="neither", tie=None)]
    else:
        d[field] = [dict(act=act)]
    return d


@pytest.mark.parametrize("dim,field,act", [
    # Every field checks an allowed prefix with an AI kind; the shared predicate's
    # forbidden prefixes need one field each.
    *((dim, field, "R1") for dim, field in PERSON_LISTS),
    ("description", "des_writes", "A2"),
    ("description", "des_writes", "P1"),
])
def test_person_lists_reject_ai_and_platform_acts(dim, field, act):
    ctx = context()
    ctx["packet_ids"].append("P1")
    ctx["act_kinds"]["P1"] = "platform_prompt"
    ctx["act_positions"]["P1"] = 5
    facts = dict(FACTS, must_not_share=[dict(id="secret", markers=["private"])])
    data = with_act(dim, field, act)
    if dim == "diligence":
        data.setdefault("dil_unshared_removals", [])
    _, errors = validate_v6(dim, data, facts, ctx, scorer="draft_11")
    assert "person_act_kind" in {e["error"] for e in errors}
