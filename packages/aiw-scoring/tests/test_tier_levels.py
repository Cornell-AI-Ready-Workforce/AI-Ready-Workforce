"""Synthetic contracts for tier calibration (L401) and point levels (L434)."""

from copy import deepcopy

import pytest

from aiw_scoring.tier_levels import derive_level, tiers_from_shares


def items_at_points(earned):
    """Keep the denominator at 20; include a hard yes when points permit."""
    hard = earned >= 3
    return [dict(id="hard", tier="hard", status="yes" if hard else "no")] + [
        dict(id=f"easy-{i}", tier="easy", status="yes" if i < earned - 3 * hard else "no")
        for i in range(17)
    ]


@pytest.mark.parametrize(
    "earned,level", [(0, 1), (1, 2), (2, 2), (3, 3), (5, 3), (6, 4), (8, 4), (9, 5)]
)
def test_point_boundaries(earned, level):
    assert derive_level(items_at_points(earned), None, {}, False) == dict(
        level=level,
        score=earned / 20,
        earned=earned,
        possible=20,
        lower_bound=False,
        reasons=["band"],
    )


@pytest.mark.parametrize("floor,level,reasons", [(False, 1, ["floor"]), (True, 5, ["band"])])
def test_floor_with_many_yes_items(floor, level, reasons):
    result = derive_level(items_at_points(12), floor, {}, False)
    assert (result["level"], result["reasons"], result["earned"]) == (level, reasons, 12)


@pytest.mark.parametrize(
    "statuses,possible,lower_bound",
    [
        (["no", "no"], 6, False),
        (["cannot_assess", "no"], 6, True),
        (["not_applicable", "not_applicable"], 0, False),
        ([], 0, False),
    ],
)
def test_zero_earned(statuses, possible, lower_bound):
    items = [dict(id=f"hard-{i}", tier="hard", status=status) for i, status in enumerate(statuses)]
    assert derive_level(items, None, {}, False) == dict(
        level=1,
        score=0.0,
        earned=0,
        possible=possible,
        lower_bound=lower_bound,
        reasons=["band"],
    )


@pytest.mark.parametrize("hard_status", ["no", "cannot_assess", "not_applicable"])
def test_nine_points_requires_a_hard_yes(hard_status):
    items = [dict(id=f"easy-{i}", tier="easy", status="yes") for i in range(9)]
    items.append(dict(id="hard", tier="hard", status=hard_status))
    result = derive_level(items, None, {}, False)
    assert result["level"] == 4
    assert result["earned"] == 9
    assert result["lower_bound"] == (hard_status == "cannot_assess")
    assert result["reasons"] == ["band", "hard_item_missing"]


@pytest.mark.parametrize(
    "fault_name", ["delegation_fault"]
)
def test_each_named_fault_blocks_level_five(fault_name):
    result = derive_level(items_at_points(9), None, {fault_name: True, "inactive": False}, False)
    assert result["level"] == 4
    assert result["reasons"] == ["band", fault_name]


@pytest.mark.parametrize(
    "earned,faults,level,reasons",
    [
        (9, {"inactive": False}, 5, ["band"]),
        (1, {"active": True}, 2, ["band"]),
        (9, {"z": True, "a": True}, 4, ["band", "a", "z"]),
    ],
)
def test_only_relevant_faults_appear_in_reasons(earned, faults, level, reasons):
    result = derive_level(items_at_points(earned), None, faults, False)
    assert (result["level"], result["reasons"]) == (level, reasons)


@pytest.mark.parametrize(
    "earned,level,capped", [(9, 3, True), (6, 3, True), (3, 3, False), (1, 2, False)]
)
def test_leak_only_caps_levels_above_three(earned, level, capped):
    result = derive_level(items_at_points(earned), None, {}, True)
    assert result["level"] == level
    assert result["reasons"] == (["band", "leak_cap"] if capped else ["band"])


@pytest.mark.parametrize(
    "earned,unknown_tier,floor,faults,leak,level,lower",
    [
        (1, "hard", None, {}, False, 2, True),
        (3, "hard", None, {}, True, 3, False),
        (6, "hard", False, {}, False, 1, False),
        (1, "easy", None, {}, False, 2, False),
        (6, "hard", None, {"fault": True}, False, 4, False),
        (6, "hard", None, {}, False, 4, True),
    ],
)
def test_lower_bound_compares_final_levels(earned, unknown_tier, floor, faults, leak, level, lower):
    items = items_at_points(earned) + [
        dict(id="unknown", tier=unknown_tier, status="cannot_assess")
    ]
    before = deepcopy(items)
    result = derive_level(items, floor, faults, leak)
    assert (result["level"], result["lower_bound"], result["earned"]) == (level, lower, earned)
    assert items == before


def test_weights_exclude_not_applicable_and_include_cannot_assess():
    items = [
        dict(id="easy-yes", tier="easy", status="yes"),
        dict(id="medium-yes", tier="medium", status="yes"),
        dict(id="hard-yes", tier="hard", status="yes"),
        dict(id="easy-no", tier="easy", status="no"),
        dict(id="medium-unknown", tier="medium", status="cannot_assess"),
        dict(id="hard-na", tier="hard", status="not_applicable"),
    ]
    assert derive_level(items, None, {}, False) == dict(
        level=4, score=6 / 9, earned=6, possible=9, lower_bound=False, reasons=["band"]
    )


@pytest.mark.parametrize(
    "share,tier",
    [
        (0, "hard"),
        (0.1499, "hard"),
        (0.15, "medium"),
        (0.4999, "medium"),
        (0.50, "easy"),
        (1, "easy"),
    ],
)
def test_tier_edges(share, tier):
    assert tiers_from_shares({"dil_1": share})["dil_1"] == {"tier": tier, "guess": False}


def test_overrides_replace_computed_tiers_and_preserve_inputs():
    shares = {"dil_1": 0.8, "dil_2": 0.2, "dil_3": 0.1, "dil_6": 0.6}
    overrides = {"dil_1": "hard", "dil_2": "easy", "dil_3": "medium", "dil_4": "hard"}
    before = deepcopy((shares, overrides))
    result = tiers_from_shares(shares, overrides)
    assert {key: result[key]["tier"] for key in shares} == {
        "dil_1": "hard",
        "dil_2": "easy",
        "dil_3": "medium",
        "dil_6": "easy",
    }
    assert result["dil_4"] == {"tier": "hard", "guess": True}
    assert (shares, overrides) == before


@pytest.mark.parametrize(
    "floor,fault,leak,status,level,lower,reasons",
    [
        ("cannot_assess", False, False, "yes", 1, True, ["floor", "floor_unknown"]),
        (False, "cannot_assess", False, "yes", 1, False, ["floor"]),
        (None, "cannot_assess", False, "yes", 4, True, ["band", "fault_unknown"]),
        (None, True, False, "yes", 4, False, ["band", "fault"]),
        (None, False, "cannot_assess", "yes", 3, True, ["band", "leak_cap", "leak_unknown"]),
        (None, False, True, "yes", 3, False, ["band", "leak_cap"]),
        (
            "cannot_assess",
            "cannot_assess",
            "cannot_assess",
            "cannot_assess",
            1,
            True,
            ["floor", "floor_unknown", "fault_unknown", "leak_unknown"],
        ),
    ],
)
def test_unknown_gates_share_one_optimistic_evaluation(
    floor, fault, leak, status, level, lower, reasons
):
    items = [dict(id=f"hard-{i}", tier="hard", status=status) for i in range(3)]
    result = derive_level(items, floor, {"fault": fault}, leak)
    assert (result["level"], result["lower_bound"], result["reasons"]) == (level, lower, reasons)


def test_combined_unknown_item_and_fault_can_raise_level_when_neither_alone_does():
    items = items_at_points(6) + [dict(id="unknown", tier="hard", status="cannot_assess")]
    result = derive_level(items, None, {"fault": "cannot_assess"}, False)
    assert (result["level"], result["lower_bound"]) == (4, True)
    assert derive_level(items, None, {"fault": False}, False)["level"] == 4
    items[-1]["status"] = "yes"
    assert derive_level(items, None, {"fault": "cannot_assess"}, False)["level"] == 4


def test_unknown_fault_below_highest_band_does_not_imply_lower_bound():
    result = derive_level(items_at_points(8), None, {"fault": "cannot_assess"}, False)
    assert (result["level"], result["lower_bound"], result["reasons"]) == (4, False, ["band"])


@pytest.mark.parametrize("earned,level", [(0, 1), (1, 2), (2, 2), (3, 3)])
def test_graded_points_count_exactly(earned, level):
    item = dict(
        kind="graded", hard_tier="hard", points_possible=3, points_earned=earned, points_unknown=0
    )
    result = derive_level([item], None, {}, False)
    assert (result["earned"], result["possible"], result["level"]) == (earned, 3, level)


@pytest.mark.parametrize(
    "earned,unknown,tier,level,lower",
    [
        (2, 0, "hard", 4, False),
        (2, 1, "hard", 4, True),
        (3, 0, "hard", 5, False),
        (3, 0, "medium", 4, False),
        (3, 0, "easy", 4, False),
    ],
)
def test_only_complete_hard_graded_item_unlocks_level_five(earned, unknown, tier, level, lower):
    items = [dict(id=f"medium-{i}", tier="medium", status="yes") for i in range(4)]
    items.append(
        dict(
            kind="graded",
            hard_tier=tier,
            points_possible=3,
            points_earned=earned,
            points_unknown=unknown,
        )
    )
    result = derive_level(items, None, {}, False)
    assert (result["level"], result["lower_bound"]) == (level, lower)
