"""Library selection admission and the independently captured cut request."""

import hashlib
import json

import pytest
from library_fixture import FIXTURES, acme_files, library_files, library_unit
from unit_fixture import BINDING, RUBRIC, unit_with_tiers

from aiw_scoring.engine_score import check_facts, facts_overlay
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.rubric import RubricError
from aiw_scoring.unit import compile_unit


def test_library_choice_for_compiled_unit_matches_existing_helper():
    from aiw_scoring.engine_api import library_choice_for
    from aiw_scoring.library_selection import library_choice

    files = acme_files()
    path, binding = "scenario/acme_ferry-rubric.json", "scenario/acme_ferry-binding.json"
    source = compile_unit(files, path, binding)
    data = json.loads(files[path])
    selection = library_choice_for(source)
    expected = json.loads(library_files(set(data.pop("exclude_items")))[RUBRIC])["library"]
    assert selection == expected
    data["library"] = selection
    files[path] = json.dumps(data)
    assert library_choice(compile_unit(files, path, binding).rubric) == selection


def test_two_removed_items_leave_the_request():
    unit = library_unit({"des_3", "des_11"})
    facts = check_facts(unit.rubric, 1, unit.facts[1], facts_overlay(unit.binding))
    package = generate_prompts(unit.rubric, facts)
    raw = package.instructions["description"]
    assert raw == (FIXTURES / "library_cut_description.txt").read_bytes()
    assert len(raw) == 19581
    assert hashlib.sha256(raw).hexdigest() == (
        "1429221d348d23065fbeb148bb4c1f7180489beb58be36a56fb184ac1ef9c69f")
    schema = package.schemas["description"]
    assert not {"des_new_content", "des_steps"} & set(schema["properties"])
    assert not {"des_new_content", "des_steps"} & set(schema["required"])
    enum = schema["properties"]["cannot_assess_items"]["items"]["properties"]["item"]["enum"]
    assert not {"des_3", "des_11"} & set(enum)


@pytest.mark.parametrize("removed,code", [
    ({"des_1"}, "unit_exclude_items_floor"),
    ({"del_5", "del_6"}, "unit_dimension_items_minimum"),
    ({"des_15"}, "unit_gate_required:des_15"),
    ({"dil_5"}, "unit_gate_parent_missing:dil_5"),
    ({"dil_4"}, "unit_gate_parent_missing:dil_5"),
])
def test_floor_below_minimum_and_gate_refusals(removed, code):
    with pytest.raises(RubricError, match=f"^{code}$"):
        library_unit(removed)


@pytest.mark.parametrize("field,code", [
    ("hash", "unit_item_hash_mismatch:des_2"),
    ("snapshot", "unit_library_snapshot_unknown"),
])
def test_hash_mismatch_or_snapshot_unknown(field, code):
    files = library_files()
    data = json.loads(files[RUBRIC])
    if field == "hash":
        data["library"]["items"]["des_2"] = "0" * 64
    else:
        data["library"]["snapshot"]["file"] = (
            "src/aiw_research/schemas/library/snapshots/missing.json")
    files[RUBRIC] = json.dumps(data)
    with pytest.raises(RubricError, match=f"^{code}$"):
        compile_unit(files, RUBRIC, BINDING)


def test_parent_and_its_gates_leave_together():
    unit = library_unit({"dil_4", "dil_5", "dil_10"})
    assert not {"dil_5", "dil_10"} & {row["id"] for row in unit.rubric.specification["gates"]}


def test_unit_tier_must_match_chosen_entry():
    files = unit_with_tiers(lambda rows: rows["des_2"].update(tier="easy"), item=False)
    data = json.loads(files[RUBRIC])
    data["library"] = json.loads(library_files()[RUBRIC])["library"]
    files[RUBRIC] = json.dumps(data)
    with pytest.raises(RubricError, match="^unit_item_tier_mismatch:des_2$"):
        compile_unit(files, RUBRIC, BINDING)


def test_explicit_selection_with_exclusions_is_refused():
    files = acme_files()
    path, binding = "scenario/acme_ferry-rubric.json", "scenario/acme_ferry-binding.json"
    data = json.loads(files[path])
    assert set(data["exclude_items"]) == {"des_3", "des_11"}
    data["library"] = json.loads(library_files()[RUBRIC])["library"]
    files[path] = json.dumps(data)
    with pytest.raises(RubricError, match="^unit_library_exclude_conflict$"):
        compile_unit(files, path, binding)


def test_parent_removal_changes_all_three_owned_prompts():
    from library_fixture import acme_unit

    files = acme_files()
    path, binding = "scenario/acme_ferry-rubric.json", "scenario/acme_ferry-binding.json"
    data = json.loads(files[path])
    data.pop("exclude_items", None)
    data["library"] = json.loads(library_files({"dil_4", "dil_5", "dil_10"})[RUBRIC])["library"]
    files[path] = json.dumps(data)
    chosen = compile_unit(files, path, binding)
    legacy = acme_unit()
    facts = check_facts(legacy.rubric, 1, legacy.facts[1], facts_overlay(legacy.binding))
    actual = generate_prompts(chosen.rubric, facts)
    expected = generate_prompts(legacy.rubric, dict(facts, must_not_share=[]))
    assert actual.instructions == expected.instructions
    assert "dil_unshared_removals" not in actual.schemas["diligence"]["properties"]
