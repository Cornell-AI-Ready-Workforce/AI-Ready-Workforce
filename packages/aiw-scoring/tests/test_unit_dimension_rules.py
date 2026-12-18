"""A unit's declared dimension set (L760) limits the library rules to those dimensions.

Synthetic ids only. The four-dimension rules keep their own tests (test_library_s3,
test_library_unit, test_unit_protected_policy, test_draft15_contract); these cases compile
the same s3 library unit once for each one-skill shape.
"""

import json
import re

import pytest
from candidates_final_fixture import answer, row, validate
from candidates_final_fixture import request as discernment_request
from test_library_judged_item import change_text, judged_files
from test_library_s3 import plain_files, request, selected_files
from unit_fixture import BINDING, RUBRIC

from aiw_scoring.engine_score import derive_cell
from aiw_scoring.library import load_snapshot
from aiw_scoring.unit import RubricError, compile_unit

PREFIX = dict(description="des_", delegation="del_", discernment="dis_", diligence="dil_")
SHAPES = ["description", "diligence", "discernment"]


def only(dimension, *, removed=(), added=()):
    """The s3 unit files with the library items and gates of one dimension."""
    items = load_snapshot("s3")["items"]
    return selected_files({key for key in items if key in removed
                           or (not key.startswith(PREFIX[dimension]) and key not in added)})


@pytest.mark.parametrize("dimension", SHAPES)
def test_a_one_skill_unit_compiles_with_only_its_items_and_gates(dimension):
    unit = compile_unit(only(dimension), RUBRIC, BINDING, [dimension])
    inventory = unit.rubric.inventory()["scored"]
    assert {dim for dim, ids in inventory.items() if ids} == {dimension}
    assert {gate["dimension"] for gate in unit.rubric.specification["gates"]} <= {dimension}


@pytest.mark.parametrize(("dimension", "code"), [
    ("description", "unit_discernment_set_locked"),
    ("diligence", "unit_discernment_set_locked"),
    ("discernment", "unit_gate_required:des_15"),
])
@pytest.mark.parametrize("dimensions", [None, list(PREFIX)], ids=["absent", "four"])
def test_the_same_files_as_a_four_dimension_unit_keep_todays_refusals(dimension, code, dimensions):
    with pytest.raises(RubricError, match=f"^{code}$"):
        compile_unit(only(dimension), RUBRIC, BINDING, dimensions)


@pytest.mark.parametrize(("dimension", "change", "code"), [
    ("description", dict(removed={"des_15"}), "unit_gate_required:des_15"),
    ("description", dict(removed={"des_1"}), "unit_exclude_items_floor"),
    ("description", dict(removed={"des_2", "des_3", "des_6", "des_10", "des_11", "des_13"}),
     "unit_dimension_items_minimum"),
    ("diligence", dict(removed={"dil_5"}), "unit_gate_parent_missing:dil_5"),
    ("diligence", dict(removed={"dil_1", "dil_2", "dil_6", "dil_7"}),
     "unit_dimension_items_minimum"),
    ("discernment", dict(removed={"dis_1"}), "unit_discernment_set_locked"),
    ("description", dict(added={"dis_1"}), "unit_item_dimension_undeclared:dis_1"),
    ("discernment", dict(added={"dil_5"}), "unit_item_dimension_undeclared:dil_5"),
    ("diligence", dict(added={"des_15"}), "unit_item_dimension_undeclared:des_15"),
], ids=["gate", "floor", "minimum", "gate-parent", "dil-minimum", "six", "other-item", "other-gate",
        "other-gate-of-description"])
def test_the_declared_dimension_keeps_its_rules(dimension, change, code):
    with pytest.raises(RubricError, match=f"^{code}$"):
        compile_unit(only(dimension, **change), RUBRIC, BINDING, [dimension])


def test_a_subset_unit_with_every_library_item_names_the_first_undeclared_one():
    snapshot = load_snapshot("s3")
    first = next(key for key in snapshot["entry_order"]
                 if key in snapshot["items"] and not key.startswith("des_"))
    with pytest.raises(RubricError, match=f"^unit_item_dimension_undeclared:{first}$"):
        compile_unit(selected_files(), RUBRIC, BINDING, ["description"])


def test_naming_all_four_compiles_exactly_as_no_field():
    named = compile_unit(selected_files(), RUBRIC, BINDING, list(PREFIX))
    absent = compile_unit(selected_files(), RUBRIC, BINDING)
    assert named.rubric.specification == absent.rubric.specification


@pytest.mark.parametrize("dimensions", [
    [], ["fluency"], ["description", "description"], "description"])
def test_a_bad_dimension_set_is_refused(dimensions):
    with pytest.raises(RubricError, match="^unit_dimensions_invalid$"):
        compile_unit(selected_files(), RUBRIC, BINDING, dimensions)


@pytest.mark.parametrize("task", [1, 2])
@pytest.mark.parametrize("dimension", SHAPES)
def test_a_one_skill_unit_sends_the_judge_the_same_request(dimension, task):
    full = compile_unit(selected_files(), RUBRIC, BINDING)
    one = compile_unit(only(dimension), RUBRIC, BINDING, [dimension])
    assert request(one, dimension, task=task) == request(full, dimension, task=task)


@pytest.mark.parametrize("trace", ["A1 M5 R3 S", "A1:ai_change R3 M5 S"])
def test_a_discernment_level_does_not_read_the_description_floor(trace):
    # The level floor names des_1; only the Description cell reads it (evidence.derive_evidence).
    req = discernment_request(trace)
    fields, errors = validate(req, answer(row("M5", dis_content_changes=True, dis_things=["T1"])))
    assert errors == []
    cells = [derive_cell(unit.rubric, "discernment", fields, req.facts, req.context)
             for unit in (compile_unit(selected_files(), RUBRIC, BINDING),
                          compile_unit(only("discernment"), RUBRIC, BINDING, ["discernment"]))]
    keys = ("level", "reasons", "item_statuses", "floor", "faults")
    assert [{key: cell[key] for key in keys} for cell in cells] == [
        {key: cells[0][key] for key in keys}] * 2
    assert cells[0]["floor"] is None


def without_discernment_and_with_an_extra_tier(files, data, row, tiers):
    """A judged-item unit on the s3 library with no Discernment items, plus a tier row of no
    item."""
    s3 = json.loads(selected_files()[RUBRIC])
    data["candidates_contract"] = s3["candidates_contract"]
    data["library"] = {**s3["library"], "items": {
        key: value for key, value in s3["library"]["items"].items() if not key.startswith("dis_")}}
    tiers["zz_extra"] = dict(tier="hard", guess=True)


@pytest.mark.parametrize("dimensions", [None, list(PREFIX)], ids=["absent", "four"])
def test_a_four_dimension_judged_unit_with_two_faults_reports_the_six_item_rule_first(dimensions):
    files = judged_files(edit=without_discernment_and_with_an_extra_tier)
    with pytest.raises(RubricError, match="^unit_discernment_set_locked$"):
        compile_unit(files, RUBRIC, BINDING, dimensions)


@pytest.mark.parametrize(("dimensions", "excluded", "item"), [
    (["description"], False, "del_5"),
    (["diligence", "delegation"], False, "des_1"),
    (["description"], True, "del_12"),
], ids=["item", "items", "gate"])
def test_a_subset_unit_without_a_library_carries_no_item_or_gate_of_another_dimension(
        dimensions, excluded, item):
    files = plain_files()
    if excluded:
        full = compile_unit(plain_files(), RUBRIC, BINDING).rubric.specification
        data = json.loads(files[RUBRIC])
        data["exclude_items"] += [row["id"] for row in full["items"]
                                  if row["dimension"] not in dimensions]
        files[RUBRIC] = json.dumps(data)
    with pytest.raises(RubricError, match=f"^unit_item_dimension_undeclared:{item}$"):
        compile_unit(files, RUBRIC, BINDING, dimensions)


def test_a_subset_unit_carries_no_judged_item_of_another_dimension():
    def diligence_choice(files, data, row, _tiers):
        data["library"]["items"] = {key: digest for key, digest in data["library"]["items"].items()
                                    if key.startswith(PREFIX["diligence"])}
        # Without item references, only the dimension rule can refuse the row.
        change_text(files, row, "text", lambda text: re.sub(r"\bitem [0-9]+", "another item", text))

    with pytest.raises(RubricError, match="^unit_item_dimension_undeclared:des_101$"):
        compile_unit(judged_files(edit=diligence_choice), RUBRIC, BINDING, ["diligence"])
