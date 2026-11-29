"""Synthetic narrowed answers, stable refusals and unchanged derivation rules."""

import json
from copy import deepcopy

import pytest
from evidence_corpus import base_case, finish
from l630_fixture import acme_v8_unit, recovery_unit
from unit_fixture import package_binding, text

from aiw_scoring.engine_score import derive_cell
from aiw_scoring.evidence_validation import validate_evidence
from aiw_scoring.levels import derive_level
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.step_schema import compile_prompt
from aiw_scoring.step_scorer_validation import validate_content


def case(edits=(), wrong=(), missing=False):
    value = base_case(False)
    value["facts"]["material_gaps"] = []
    answer = value["answers"]["discernment"]
    answer["dis_unreasoned_edits"] = [dict(item=item, act="R3") for item in edits]
    answer["dis_standing_wrong"] = [dict(item=item, act="R3") for item in wrong]
    if missing:
        ref = "MISSING: synthetic final revision"
        value["context_updates"] = dict(missing_final_refs=[ref], missing_refs=[ref])
    return finish(value, "l630", (), False)


def content(spec, value):
    schema = generate_prompts(spec, value["facts"]).schemas["discernment"]
    return validate_content(
        json.dumps(value["answers"]["discernment"]), "discernment", compile_prompt(schema, ""),
        value["facts"], value["context"], scorer="draft_11",
    )


@pytest.mark.parametrize("unit", [recovery_unit, lambda: acme_v8_unit("s2")],
                         ids=["recovery_v2", "acme_v8"])
@pytest.mark.parametrize("edits,wrong", [((), ()), (("T1",), ()), (("T1",), ("T1",))])
def test_narrowed_answers_validate(unit, edits, wrong):
    value = case(edits, wrong)
    data, errors = content(unit().rubric, value)
    assert errors == []
    assert data == value["answers"]["discernment"]


@pytest.mark.parametrize("unit", [package_binding, recovery_unit], ids=["v1", "v2"])
@pytest.mark.parametrize("bad,code", [
    ("unknown", "unknown_item_id"), ("duplicate", "duplicate_facts_id"),
    ("not_final", "standing_wrong_not_present_final"), ("required", "schema:required"),
])
def test_admission_keeps_refusal_codes(unit, bad, code):
    value = case(("T1",), ("T1",))
    answer = value["answers"]["discernment"]
    if bad == "unknown":
        answer["dis_standing_wrong"][0]["item"] = "unknown_synthetic_item"
    elif bad == "duplicate":
        answer["dis_standing_wrong"] *= 2
    elif bad == "not_final":
        answer["dis_standing_wrong"][0]["act"] = "R1"
    else:
        del answer["dis_standing_wrong"]
    spec = unit().rubric
    assert code in {row["error"] for row in validate_evidence(spec, "discernment", answer,
                                                              value["facts"], value["context"])[1]}
    # The live judge check (validate_content) reports required without the schema prefix.
    expected = "required" if bad == "required" else code
    assert expected in {row["error"] for row in content(spec, value)[1]}


def without_descriptions(value):
    if isinstance(value, dict):
        return {key: without_descriptions(child) for key, child in value.items()
                if key != "description"}
    if isinstance(value, list):
        return [without_descriptions(child) for child in value]
    return value


def test_only_the_standing_wrong_description_changes():
    before = json.loads(text("schemas/steps_v6/discernment.schema.json"))
    after = json.loads(text("schemas/steps_v6/discernment-l630.schema.json"))
    assert without_descriptions(before) == without_descriptions(after)
    before["properties"]["dis_standing_wrong"]["description"] = (
        after["properties"]["dis_standing_wrong"]["description"]
    )
    assert before == after


@pytest.mark.parametrize("edits,wrong,missing", [
    ((), (), False), (("T1",), (), False), (("T1",), ("T1",), False), (("T1",), ("T2",), False),
    ((), (), True), (("T1",), (), True), (("T1",), ("T1",), True),
])
def test_narrowing_preserves_hand_fix_and_engine_derivation(edits, wrong, missing):
    value = case(edits, wrong, missing)
    narrowed = deepcopy(value["answers"]["discernment"])
    narrowed["dis_standing_wrong"] = [row for row in narrowed["dis_standing_wrong"]
                                     if row["item"] in edits]
    v1, v2 = package_binding().rubric, recovery_unit().rubric
    cells = [derive_cell(spec, "discernment", answer, value["facts"], value["context"])
             for spec, answer in (
                 (v2, value["answers"]["discernment"]), (v2, narrowed), (v1, narrowed)
             )]
    assert cells[0]["item_statuses"] == cells[1]["item_statuses"]
    assert cells[1] == cells[2]
    assert cells[0]["item_statuses"]["dis_13"] == cells[1]["item_statuses"]["dis_13"]
    for cell in cells:
        level = derive_level(v2, cell["items"], cell["floor"], cell["faults"], cell["leak"],
                             dimension="discernment")
        assert cell["level"] == level["level"]
    base = derive_cell(v2.base, "discernment", narrowed, value["facts"], value["context"])
    if not narrowed["dis_standing_wrong"]:
        assert base["item_statuses"]["dis_11"] == ("cannot_assess" if missing else "no")
    assert v1.specification["items"] == v2.specification["items"]
    assert v1.tiers == v2.tiers
    assert v1.specification["level_rule"] == v2.specification["level_rule"]


@pytest.mark.parametrize("unit", [package_binding, recovery_unit], ids=["v1", "v2"])
def test_narrowing_outside_edits_with_missing_final_requires_marker(unit):
    value = case(("T1",), ("T2",), missing=True)
    spec = unit().rubric
    full = derive_cell(spec, "discernment", value["answers"]["discernment"],
                       value["facts"], value["context"])
    assert full["item_statuses"]["dis_13"] == "yes"

    narrowed = deepcopy(value)
    answer = narrowed["answers"]["discernment"]
    edited = {row["item"] for row in answer["dis_unreasoned_edits"]}
    answer["dis_standing_wrong"] = [row for row in answer["dis_standing_wrong"]
                                     if row["item"] in edited]
    assert answer["dis_standing_wrong"] == []
    assert answer["cannot_assess_items"] == []
    data, errors = content(spec, narrowed)
    assert data is None
    assert {row["error"] for row in errors} == {"missing_final_required"}

    answer["cannot_assess_items"].append(dict(
        item="dis_11", reason="absent_record",
        ref=value["context"]["missing_final_refs"][0], note="",
    ))
    assert content(spec, narrowed)[1] == []
    marked = derive_cell(spec, "discernment", answer, value["facts"], value["context"])
    assert marked["item_statuses"]["dis_13"] == "cannot_assess"
    base = derive_cell(spec.base, "discernment", answer, value["facts"], value["context"])
    assert base["item_statuses"]["dis_11"] == "cannot_assess"
