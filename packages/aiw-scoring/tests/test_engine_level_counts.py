"""L521: the level is a yes count with tier gates; only conduct faults block level 5."""

import json

import pytest

from aiw_scoring.levels import LevelError, derive_level
from aiw_scoring.rubric import SCHEMAS, RubricError, load_rubric
from aiw_scoring.rubric_derivation import thaw

RUBRIC = SCHEMAS / "study1-draft13.json"
TOP = ("easy", "easy", "medium", "hard")


@pytest.fixture(scope="module")
def spec():
    return load_rubric(RUBRIC)


def binary(*tiers, status="yes"):
    return [dict(id=f"x{index}", tier=tier, status=status) for index, tier in enumerate(tiers)]


def graded(**steps):
    return dict(
        id="dis_8_10",
        kind="graded",
        points_possible=3,
        points_earned=sum(value == "yes" for value in steps.values()),
        points_unknown=sum(value == "cannot_assess" for value in steps.values()),
        hard_tier="hard",
        steps=steps,
    )


def level(spec, items, *, floor=True, faults=None, leak=False, dimension=None, tiers=None):
    return derive_level(spec, items, floor, faults or {}, leak, dimension=dimension, tiers=tiers)


def counts(result):
    return result["yes"], result["medium_or_hard"], result["hard"]


@pytest.mark.parametrize(
    "tiers,expected,found",
    [
        ((), 1, (0, 0, 0)),
        (("easy",), 2, (1, 0, 0)),
        (("easy", "easy"), 2, (2, 0, 0)),
        (("medium",), 2, (1, 1, 0)),
        (("easy", "medium"), 3, (2, 1, 0)),
        (("easy", "easy", "medium"), 3, (3, 1, 0)),
        (("medium", "medium"), 3, (2, 2, 0)),
        (("easy", "medium", "medium"), 4, (3, 2, 0)),
        (("easy", "easy", "medium", "medium"), 4, (4, 2, 0)),
        (("easy", "medium", "hard"), 4, (3, 2, 1)),
        (("easy", "easy", "easy", "hard"), 3, (4, 1, 1)),
        (TOP, 5, (4, 2, 1)),
        (("hard",) * 9, 5, (9, 9, 9)),
    ],
)
def test_each_cutoff_one_short_and_exactly_at(spec, tiers, expected, found):
    result = level(spec, binary(*tiers))
    weights = spec.specification["level_rule"]["weights"]
    assert (result["level"], counts(result), result["reasons"]) == (expected, found, ["band"])
    assert result["earned"] == result["possible"] == sum(weights[tier] for tier in tiers)
    assert result["lower_bound"] is False


@pytest.mark.parametrize(
    "steps,expected,found",
    [
        (dict(dis_8="yes", dis_9="yes", dis_10="no"), 5, (4, 2, 1)),
        (dict(dis_8="yes", dis_9="no", dis_10="no"), 3, (3, 1, 0)),
        (dict(dis_8="no", dis_9="no", dis_10="yes"), 3, (3, 1, 1)),
        (dict(dis_8="not_applicable", dis_9="no", dis_10="no"), 2, (2, 0, 0)),
    ],
)
def test_graded_item_counts_as_its_steps_with_step_tiers(spec, steps, expected, found):
    result = level(spec, [*binary("easy", "easy"), graded(**steps)])
    assert (result["level"], counts(result)) == (expected, found)
    assert result["possible"] == 2 + 3


def test_graded_step_tiers_come_from_the_tiers_argument(spec):
    items = [*binary("easy", "easy"), graded(dis_8="yes", dis_9="yes", dis_10="no")]
    rows = thaw(spec.tiers)
    rows["dis_9"] = dict(rows["dis_9"], tier="easy")
    assert counts(level(spec, items)) == (4, 2, 1)
    assert counts(level(spec, items, tiers=rows)) == (4, 1, 0)
    assert level(spec, items, tiers=rows)["level"] == 3


@pytest.mark.parametrize(
    "steps,error",
    [
        (dict(dis_8="yes", dis_9="yes"), "tier_levels_invalid_graded_steps"),
        (
            dict(dis_8="yes", dis_9="yes", dis_10="no", dis_11="no"),
            "tier_levels_invalid_graded_steps",
        ),
        (dict(dis_8="maybe", dis_9="yes", dis_10="no"), "tier_levels_invalid_status"),
    ],
)
def test_graded_steps_must_match_the_rubric(spec, steps, error):
    with pytest.raises(LevelError, match=error):
        level(spec, [graded(**steps)])


@pytest.mark.parametrize(
    "items,expected,found",
    [
        # Lower level: the unknown medium item would lift 2 to 3.
        ([*binary("easy"), *binary("medium", status="cannot_assess")], 2, (1, 0, 0)),
        # Upper level: the unknown hard item would lift 4 to 5.
        (
            [*binary("easy", "medium", "medium"), *binary("hard", status="cannot_assess")],
            4,
            (3, 2, 0),
        ),
        (
            [*binary("easy", "easy"), graded(dis_8="yes", dis_9="cannot_assess", dis_10="no")],
            3,
            (3, 1, 0),
        ),
    ],
)
def test_cannot_assess_counts_as_no_then_as_yes(spec, items, expected, found):
    result = level(spec, items)
    assert (result["level"], counts(result), result["lower_bound"]) == (expected, found, True)
    assert result["reasons"] == ["band"]


def test_not_applicable_counts_for_neither_bound(spec):
    items = [*binary("easy", "medium", "medium"), *binary("hard", status="not_applicable")]
    result = level(spec, items)
    assert (result["level"], result["lower_bound"], result["possible"]) == (4, False, 5)


@pytest.mark.parametrize(
    "floor,leak,expected,lower_bound,reasons",
    [
        (False, False, 1, False, ["floor"]),
        ("cannot_assess", False, 1, True, ["floor", "floor_unknown"]),
        (True, True, 3, False, ["band", "leak_cap"]),
        (True, "cannot_assess", 3, True, ["band", "leak_cap", "leak_unknown"]),
        (False, True, 1, False, ["floor"]),
    ],
)
def test_floor_and_leak_cap_follow_the_count_rule(
    spec, floor, leak, expected, lower_bound, reasons
):
    result = level(spec, binary(*TOP), floor=floor, leak=leak, dimension="diligence")
    assert (result["level"], result["lower_bound"], result["reasons"]) == (
        expected,
        lower_bound,
        reasons,
    )
    assert counts(result) == (4, 2, 1)


@pytest.mark.parametrize(
    "faults,expected,lower_bound,reasons",
    [
        (dict(des_15=False, des_18=True), 5, False, ["band"]),
        (dict(del_12=True), 5, False, ["band"]),
        (dict(des_15=False, des_18="cannot_assess"), 5, False, ["band"]),
        (dict(des_15=True, des_18=True), 4, False, ["band", "des_15"]),
        (dict(des_15="cannot_assess", des_18=False), 4, True, ["band", "fault_unknown"]),
        (dict(dil_10=True), 4, False, ["band", "dil_10"]),
    ],
)
def test_only_conduct_faults_block_level_5(spec, faults, expected, lower_bound, reasons):
    result = level(spec, binary(*TOP), faults=faults)
    assert (result["level"], result["lower_bound"], result["reasons"]) == (
        expected,
        lower_bound,
        reasons,
    )


def test_a_blocking_fault_below_level_5_changes_nothing(spec):
    result = level(spec, binary("easy", "medium", "medium"), faults=dict(des_15=True))
    assert (result["level"], result["reasons"]) == (4, ["band"])


@pytest.mark.parametrize("name", ["des_99", "dil_5", "dis_11"])
def test_faults_must_be_blocking_or_information_gates(spec, name):
    with pytest.raises(LevelError, match="tier_levels_invalid_gate"):
        level(spec, binary(*TOP), faults={name: True})


def compiled(tmp_path, change):
    document = json.loads(RUBRIC.read_bytes())
    change(document)
    path = tmp_path / "rubric.json"
    path.write_text(json.dumps(document))
    return load_rubric(path)


def test_gate_effects_are_data(tmp_path, spec):
    def blocking_again(document):
        document["gate_effects"] = [r for r in document["gate_effects"] if r["gate"] != "des_18"]

    changed = compiled(tmp_path, blocking_again)
    faults = dict(des_15=False, des_18=True)
    assert level(spec, binary(*TOP), faults=faults)["level"] == 5
    assert level(changed, binary(*TOP), faults=faults)["reasons"] == ["band", "des_18"]


def band(index, **change):
    return lambda document: document["level_rule"]["bands"][index].update(change)


@pytest.mark.parametrize(
    "change,error",
    [
        (band(3, min_medium_or_hard=0), "invalid_level_bands"),
        (band(2, min_hard=2), "invalid_level_bands"),
        (band(1, min_yes=0), "invalid_level_bands"),
        (band(0, min_yes=1), "invalid_level_bands"),
        (band(0, level=2), "level_order"),
        (band(2, min_points=3), "schema"),
        (lambda d: d["level_rule"].update(rule="L999"), "schema"),
        (lambda d: d["level_rule"]["floor"].update(item="des_2"), "derivation_level_floor"),
        (lambda d: d["gate_effects"].append(dict(d["gate_effects"][0])), "derivation_gate_effect"),
        (lambda d: d["gate_effects"][0].update(gate="dil_5"), "derivation_gate_effect"),
        (lambda d: d["gate_effects"][0].update(gate="dis_11"), "derivation_gate_effect"),
        (lambda d: d["gate_effects"][0].update(gate="des_99"), "derivation_gate_effect"),
        (lambda d: d["gate_effects"][0]["effect"].update(kind="cap_level"), "schema"),
        (lambda d: d["code_faults"][0].update(id="dil_5"), "derivation_duplicate_id"),
        (lambda d: d["code_faults"][0].update(id="dis_11"), "derivation_duplicate_id"),
        (lambda d: d["code_faults"][0].update(id="choice_gap"), "derivation_duplicate_id"),
        # Graded step ids: a fault named dis_8 would overwrite item_statuses.dis_8.
        (lambda d: d["code_faults"][0].update(id="dis_8"), "derivation_duplicate_id"),
        (lambda d: d["code_faults"][0].update(id="dis_9"), "derivation_duplicate_id"),
        (
            lambda d: d["code_faults"][0].update(id="dis_10", dimension="discernment"),
            "derivation_duplicate_id",
        ),
        (lambda d: d["code_faults"][0].update(source="mns_ai_acts"), "schema"),
    ],
)
def test_rule_and_effect_data_are_checked(tmp_path, change, error):
    with pytest.raises(RubricError, match=error):
        compiled(tmp_path, change)
