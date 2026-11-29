"""Synthetic L442/L444-L448 contracts, independent of saved study answers."""

import json
from copy import deepcopy
from dataclasses import FrozenInstanceError

import pytest
from draft7_fixture import mark, named
from evidence_corpus import MISSING, finish
from item21_fixture import before_item_21, schema_before_item_21
from level_corpus import with_passes

from aiw_scoring.evidence_context import chat_marker_acts
from aiw_scoring.evidence_validation import validate_evidence
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.rubric import SCHEMAS, RubricError, load_rubric
from aiw_scoring.rubric_derivation import thaw
from aiw_scoring.scoring import derive_score
from aiw_scoring.tiers import compute_tiers, retier

RUBRIC = SCHEMAS / "study1-draft13.json"


@pytest.fixture(scope="module")
def spec():
    return load_rubric(RUBRIC)


def case_for(dim, count=0, active=False):
    case = with_passes(dim, count, active)
    case["facts"]["material_gaps"] = ["gap_format", "gap_reason"]
    return case


def score(spec, dim, case):
    active = bool(case["facts"]["must_not_share"])
    case = finish(case, "draft13", (), active)
    answer, facts, context = case["answers"][dim], case["facts"], case["context"]
    if dim == "description":
        # The fixtures build draft 11 answers; draft 13 adds this field (L523).
        answer.setdefault("des_off_topic", [])
    if active:
        # The legacy fixture context predates mns_chat_acts; the engine context adds it (L521).
        context["mns_chat_acts"] = chat_marker_acts(case["packet"], facts)
    _, errors = validate_evidence(spec, dim, answer, facts, context)
    assert not errors, errors
    return derive_score(spec, dim, answer, facts, context)


@pytest.mark.parametrize("active", [False, True])
def test_frozen_judge_bytes_inventory_and_shared_cuts(spec, active):
    facts = case_for("diligence", active=active)["facts"]
    # The draft 11 judge bytes: the base without the L523 Description contract.
    older = load_rubric(RUBRIC, description_contract=False).base
    before, after = (generate_prompts(s, facts) for s in (older, spec))
    assert before.template == after.template
    instructions, schemas = dict(after.instructions), dict(after.schemas)
    # The only judge change: the three L523 inserts and the des_off_topic field.
    instructions["description"] = before_item_21(instructions["description"])
    schemas["description"] = schema_before_item_21(schemas["description"])
    assert dict(before.instructions) == instructions
    assert json.dumps(before.schemas) == json.dumps(schemas)
    inventory = spec.inventory(must_not_share=active)
    assert "dis_13" in inventory["scored"]["discernment"]
    assert "dis_11" not in inventory["faults"]["discernment"]
    assert "dil_9" in inventory["scored"]["diligence"]
    assert ("dil_4" in inventory["scored"]["diligence"]) is active
    assert "del_13" not in inventory["scored"]["delegation"]
    assert [
        (row["min_yes"], row["min_medium_or_hard"], row["min_hard"])
        for row in spec.specification["level_rule"]["bands"]
    ] == [(0, 0, 0), (1, 0, 0), (2, 1, 0), (3, 2, 0), (4, 2, 1)]
    assert (
        spec.specification["calibration"]["final_tiers"]["sha256"]
        == "e757c9f98343941ae14970d454a70aa5d7097543df974aa32e931d03f1737393"
    )
    assert dict(spec.tiers["dil_9"]) == dict(tier="hard", guess=False)
    with pytest.raises(FrozenInstanceError):
        spec.base = None
    with pytest.raises(TypeError):
        spec.specification["derivation"]["items"][0]["source"] = "dis_standing_wrong"


@pytest.mark.parametrize(
    "fixed,wrong,whole_unknown,missing,expected",
    [
        ([], [], False, False, "no"),
        (["T1"], ["T1"], False, False, "no"),
        (["T1", "T2"], ["T1"], False, False, "yes"),
        ([], [], True, False, "cannot_assess"),
        (["T1"], [], True, False, "yes"),
        (["T1"], [], False, True, "cannot_assess"),
    ],
)
def test_hand_fix_precedence_and_standing_fault_removal(
    spec, fixed, wrong, whole_unknown, missing, expected
):
    case = case_for("discernment")
    answer = case["answers"]["discernment"]
    answer["dis_unreasoned_edits"] = [dict(item=item, act="R3") for item in fixed]
    answer["dis_standing_wrong"] = [dict(item=item, act="R3") for item in wrong]
    if whole_unknown:
        answer["cannot_assess_items"] = [
            mark(item, ref=MISSING)
            for item in ("dis_1", "dis_2", "dis_3", "dis_4", "dis_12", "dis_8", "dis_9", "dis_10")
        ]
    if missing:
        case["packet"]["final"][0]["body"] = MISSING
    result = score(spec, "discernment", case)
    item = next(i for i in result["items"] if i["id"] == "dis_13")
    assert item == dict(
        id="dis_13",
        tier="hard",
        guess=False,
        status=expected,
        acts=["R3"] if expected == "yes" else [],
    )
    for field in ("faults", "gates", "item_statuses"):
        assert "dis_11" not in result[field]
    assert all(row["item"] != "dis_11" for row in result["cannot_assess"])


@pytest.mark.parametrize(
    "gaps,level,choice,reason",
    [
        # L521: des_18 is information only; no gap blocks level 5.
        ([], 5, False, False),
        (["gap_reason"], 5, False, True),
        (["gap_format"], 5, True, False),
        (["gap_reason", "gap_format"], 5, True, True),
    ],
)
def test_gaps_stay_in_the_output_and_keep_level_5(spec, gaps, level, choice, reason):
    case = case_for("description", 9)
    case["answers"]["description"]["des_material_gaps"] = [
        dict(id=gap, acts=["A1"]) for gap in gaps
    ]
    result = score(spec, "description", case)
    assert (result["level"], result["choice_gap"], result["reason_gap"]) == (level, choice, reason)
    assert result["faults"]["des_18"] is bool(gaps)
    assert result["lower_bound"] is False
    assert result == retier(spec, result, thaw(spec.tiers))


def test_unknown_gap_and_missing_final_are_distinct(spec):
    case = case_for("description", 9)
    case["packet"]["final"][0]["body"] = MISSING
    result = score(spec, "description", case)
    assert result["choice_gap"] == result["reason_gap"] == "cannot_assess"
    assert (result["level"], result["lower_bound"]) == (5, False)
    case = case_for("description")
    case["facts"]["material_gaps"] = ["unsupported"]
    with pytest.raises(ValueError, match="^unknown_gap_kind$"):
        score(spec, "description", case)


@pytest.mark.parametrize(
    "basis,has_items,unknown,expected",
    [
        ("src", True, False, "yes"),
        ("F1", True, False, "yes"),
        ("inputs", True, False, "no"),
        ("brief", True, False, "no"),
        ("request_email", True, False, "no"),
        ("other_deliverable", True, False, "no"),
        ("none", True, False, "no"),
        ("src", False, False, "no"),
        ("src", False, True, "cannot_assess"),
    ],
)
def test_named_basis_and_inherited_uncertainty(spec, basis, has_items, unknown, expected):
    case = case_for("diligence", 4)
    row = named(act="M4", reported="A2", closed="M5")
    row["basis"] = basis
    if not has_items:
        row["items"] = []
    case["answers"]["diligence"]["dil_named_checks"] = [row]
    if unknown:
        case["answers"]["diligence"]["cannot_assess_items"] = [mark("dil_1", ref=MISSING)]
    result = score(spec, "diligence", case)
    item = next(i for i in result["items"] if i["id"] == "dil_9")
    assert item["status"] == expected
    assert item["tier"] == "hard"
    acts = (
        (["A2", "M4", "M5"] if basis == "src" else ["A2", "F1", "M4", "M5"])
        if expected == "yes"
        else []
    )
    assert item["acts"] == acts
    if unknown:
        assert [m for m in result["cannot_assess"] if m["item"] == "dil_9"] == [
            dict(result["cannot_assess"][0], item="dil_9")
        ]


def test_frozen_tiers_cannot_be_recalibrated_or_overridden(spec):
    with pytest.raises(ValueError, match="^frozen_derivation_tiers$"):
        compute_tiers(spec, [], {}, [])
    tiers = thaw(spec.tiers)
    tiers["dil_9"]["tier"] = "easy"
    case = finish(case_for("diligence"), "tiers", (), False)
    with pytest.raises(ValueError, match="^frozen_derivation_tiers$"):
        derive_score(
            spec,
            "diligence",
            case["answers"]["diligence"],
            case["facts"],
            case["context"],
            tiers=tiers,
        )


@pytest.mark.parametrize(
    "change,error",
    [
        (lambda d: d.update(prose={}), "schema"),
        (lambda d: d["base"].update(sha256="0" * 64), "reference_hash_mismatch"),
        (lambda d: d["tiers"].update(sha256="0" * 64), "reference_hash_mismatch"),
        (lambda d: d["items"][0].update(unknown_from="del_5"), "derivation_unknown_source"),
        (lambda d: d["items"][1].update(id="dis_13"), "derivation_duplicate_id"),
        (lambda d: d["gap_flags"][0].update(blocking="absent"), "derivation_gap_fault"),
    ],
)
def test_overlay_refuses_unbound_or_prompt_controls(tmp_path, change, error):
    data = json.loads(RUBRIC.read_bytes())
    change(data)
    path = tmp_path / "rubric.json"
    path.write_text(json.dumps(data))
    with pytest.raises(RubricError, match=error):
        load_rubric(path)


@pytest.mark.parametrize(
    "dimension,section,change,field,before,after",
    [
        ("discernment", "items", {"source": "dis_standing_wrong"}, "dis_13", "yes", "no"),
        ("diligence", "items", {"exclude": ["src"]}, "dil_9", "yes", "no"),
    ],
)
def test_overlay_data_selects_derived_behavior(
    tmp_path, spec, dimension, section, change, field, before, after
):
    document = json.loads(RUBRIC.read_bytes())
    row = next(r for r in document[section] if r["dimension"] == dimension)
    row.update(change)
    path = tmp_path / "changed-rubric.json"
    path.write_text(json.dumps(document))
    changed = load_rubric(path)
    case = case_for(
        dimension, 9 if dimension == "description" else 4 if dimension == "diligence" else 0
    )
    if dimension == "discernment":
        case["answers"][dimension]["dis_unreasoned_edits"] = [dict(item="T1", act="R3")]
    if dimension == "description":
        case["answers"][dimension]["des_material_gaps"] = [dict(id="gap_reason", acts=["A1"])]

    def value(contract):
        result = score(contract, dimension, deepcopy(case))
        return result["level"] if field == "level" else result["item_statuses"][field]

    assert (value(spec), value(changed)) == (before, after)


def test_gap_blocking_field_applies_only_when_des_18_blocks(tmp_path, spec):
    """L521 makes des_18 information; a rubric that makes it block again uses the gap field."""
    case = case_for("description", 9)
    case["answers"]["description"]["des_material_gaps"] = [dict(id="gap_reason", acts=["A1"])]

    def changed(blocking):
        document = json.loads(RUBRIC.read_bytes())
        document["gate_effects"] = [r for r in document["gate_effects"] if r["gate"] != "des_18"]
        document["gap_flags"][0]["blocking"] = blocking
        path = tmp_path / f"{blocking}.json"
        path.write_text(json.dumps(document))
        return load_rubric(path)

    contracts = (spec, changed("choice_gap"), changed("reason_gap"))
    assert [score(c, "description", deepcopy(case))["level"] for c in contracts] == [5, 5, 4]
