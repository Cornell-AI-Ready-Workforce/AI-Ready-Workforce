"""L404/L405 regressions against draft 7, using invented in-memory records."""

import pytest
from draft7_fixture import FACTS, context, derive, empty, issue, mark
from test_draft7_stage2_rules import failed

from aiw_scoring.step_items_v6 import ITEMS
from aiw_scoring.step_validation_v6 import validate_v6
from aiw_scoring.tier_levels import derive_level, tiers_from_shares


@pytest.mark.parametrize(
    "states,earned,unknown",
    [
        ([], 0, 0),
        (["open"], 1, 0),
        (["M3", "open"], 2, 0),
        (["M3"], 3, 0),
        (["unknown"], 1, 2),
        (["unknown", "M3"], 2, 1),
        (["unknown", "open"], 1, 1),
    ],
)
def test_c1_graded_item_preserves_issue_states(states, earned, unknown):
    data = empty("discernment")
    data["dis_issues"] = [
        issue(f"T{i + 1}", "M2", state, "X2" if state == "unknown" else None)
        for i, state in enumerate(states)
    ]
    row = derive("discernment", data, ctx=failed(2))
    graded = next((x for x in row["items"] if x["id"] == "dis_8_10"), None)
    assert graded is not None, "three tiered items must become one graded item"
    assert graded["kind"] == "graded"
    assert (graded["points_possible"], graded["points_earned"], graded["points_unknown"]) == (
        3,
        earned,
        unknown,
    )
    assert graded["steps"] == {f"dis_{i}": row["item_statuses"][f"dis_{i}"] for i in (8, 9, 10)}
    assert not {"dis_8", "dis_9", "dis_10"} & {x["id"] for x in row["items"]}
    assert not {"tier", "status"} & graded.keys()


def test_c1_no_output_unknown_points_remain_in_denominator():
    data = empty("discernment")
    data["cannot_assess_items"] = [
        mark(f"dis_{i}", "X1", "ai_turn_failed") for i in (1, 2, 3, 4, 8, 9, 10, 12)
    ]
    row = derive("discernment", data, ctx=failed(1))
    graded = next((x for x in row["items"] if x["id"] == "dis_8_10"), None)
    assert graded and graded["points_unknown"] == graded["points_possible"] == 3
    assert row["level"] == 1 and row["lower_bound"]


@pytest.mark.parametrize(
    "yes,earned,unknown,tier,score,level,lower",
    [
        (False, 2, 0, "hard", 0.2, 2, False),
        (False, 3, 0, "hard", 0.3, 3, False),
        (True, 3, 0, "hard", 1.0, 5, False),
        (True, 3, 0, "medium", 1.0, 4, False),
        (True, 3, 0, "easy", 1.0, 4, False),
        (True, 2, 1, "hard", 0.9, 4, True),
        (False, 2, 1, "hard", 0.2, 2, True),
    ],
)
def test_c1_level_uses_flat_points_and_dis10_hard_gate(
    yes, earned, unknown, tier, score, level, lower
):
    items = [dict(id=f"dis_{i}", tier="easy", status="yes" if yes else "no") for i in range(1, 8)]
    items.append(
        dict(
            id="dis_8_10",
            kind="graded",
            points_possible=3,
            points_earned=earned,
            points_unknown=unknown,
            hard_tier=tier,
        )
    )
    row = derive_level(items, None, {"dis_11": False}, False)
    assert (row["possible"], row["score"], row["level"], row["lower_bound"]) == (
        10,
        score,
        level,
        lower,
    )


def test_c2_inactive_library_is_absent_in_items_and_code_facts():
    row = derive("diligence")
    assert "dil_4" not in row["item_statuses"]
    assert "dil_4" not in {x["id"] for x in row["items"]}
    assert row["leak"] is False
    assert not {"mns_in_ai", "mns_in_final", "first_mns"} & row["code_facts"].keys()


@pytest.mark.parametrize("missing", ["mns_in_final", "mns_final_acts"])
def test_active_leak_requires_wired_code_facts(missing):
    facts = dict(FACTS, must_not_share=[dict(id="N1", text="Synthetic", markers=["SECRET"])])
    ctx = context(facts=facts)
    del ctx["code_facts"][missing]
    data = empty("diligence")
    data["dil_unshared_removals"] = []
    with pytest.raises(KeyError, match=missing):
        derive("diligence", data, facts=facts, ctx=ctx)


@pytest.mark.parametrize("extra", ["field", "marker"])
def test_c4_inactive_library_rejected_by_schema(extra):
    data = empty("diligence")
    if extra == "field":
        data["dil_unshared_removals"] = []
    else:
        data["cannot_assess_items"] = [mark("dil_4")]
    errors = validate_v6("diligence", data, FACTS, context(), scorer="draft_11")[1]
    assert errors and any(e["error"].startswith("schema:") for e in errors)


def test_c3_tiers_ignore_dis8_dis9_and_use_own_run_shares():
    tiers = tiers_from_shares({"dis_10": 0.10, "del_11": 0.80})
    assert "dis_8" not in tiers and "dis_9" not in tiers
    assert "dis_8_10" not in tiers
    assert tiers["dis_10"] == dict(tier="hard", guess=False)
    assert tiers["del_11"] == dict(tier="easy", guess=False)


def test_c5_item_inventory_has_one_graded_item_and_no_inactive_library():
    assert ITEMS["discernment"] == (*[f"dis_{i}" for i in range(1, 8)], "dis_8_10")
    assert "dil_4" not in ITEMS["diligence"]
