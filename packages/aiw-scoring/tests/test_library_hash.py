"""Snapshot hashes cover scoring bodies and exclude unpinned card metadata."""

from copy import deepcopy
from dataclasses import replace

import pytest

from aiw_scoring.library import (
    check_snapshot,
    item_hash,
    load_entries,
    load_snapshot,
    shipped_rubric,
)
from aiw_scoring.rubric import RubricError


def test_changed_entry_without_snapshot_hash_is_refused():
    entries = load_entries()
    entries["des_2"]["item"]["filters"] = []
    with pytest.raises(RubricError, match="library_item_hash_mismatch:des_2"):
        check_snapshot(entries, load_snapshot())


# The hash selects scoring fields explicitly; retain scalar and list metadata.
@pytest.mark.parametrize("field", ["status", "scenarios"])
def test_nonbehavior_metadata_does_not_change_item_hash(field):
    entry = load_entries()["des_2"]
    snapshot, spec = load_snapshot(), shipped_rubric()
    changed = deepcopy(entry)
    changed[field] = [] if isinstance(entry[field], list) else "changed"
    assert item_hash(changed, snapshot, spec) == item_hash(entry, snapshot, spec)


@pytest.mark.parametrize("part", ["prose", "schema"])
def test_owned_bytes_change_the_item_hash(part):
    entry, snapshot, spec = load_entries()["des_2"], load_snapshot(), shipped_rubric()
    if part == "prose":
        piece = next(p for p in snapshot["layout"]["description"]
                     if "des_goal" in p["owners"])
        start = piece["section"]["range"][0]
        key = piece["section"]["prose"]
        raw = spec.prose[key]
        spec2 = replace(spec, prose={**spec.prose, key: raw[:start] + b"!" + raw[start + 1:]})
    else:
        import json

        wire = json.loads(spec.templates["description_wire"])
        wire["properties"]["des_goal"]["minItems"] = 1
        spec2 = replace(spec, templates={
            **spec.templates, "description_wire": json.dumps(wire).encode(),
        })
    assert item_hash(entry, snapshot, spec2) != item_hash(entry, snapshot, spec)


@pytest.mark.parametrize("body", ["filter", "unknown"])
def test_named_policy_body_change_moves_item_hash(body):
    from aiw_scoring.library import plain

    entry, snapshot, spec = load_entries()["des_3"], load_snapshot(), shipped_rubric()
    policies = plain(spec.policies)
    if body == "filter":
        policies["filters"]["before_file"]["before_submission"] = True
    else:
        policies["unknown_policies"]["standard"]["case_one"] = "first_failed_turn_if_not_passed"
    changed = replace(spec, policies=policies)
    assert item_hash(entry, snapshot, changed) != item_hash(entry, snapshot, spec)


def test_named_tier_profile_body_change_moves_item_hash():
    from aiw_scoring.library import plain

    entry, snapshot, spec = load_entries()["des_3"], load_snapshot(), shipped_rubric()
    policies = plain(spec.policies)
    name, = entry["policy"]["tier_profiles"]
    policies["item_profiles"][name]["tier_policy"] = "inherit"
    changed = replace(spec, policies=policies)
    assert item_hash(entry, snapshot, changed) != item_hash(entry, snapshot, spec)


def test_card_ownership_metadata_does_not_change_item_hash():
    entry, snapshot, spec = load_entries()["des_2"], load_snapshot(), shipped_rubric()
    changed = deepcopy(entry)
    changed["policy"]["question_source"] = None
    changed["policy"]["field_items"] = []
    assert item_hash(changed, snapshot, spec) == item_hash(entry, snapshot, spec)


def test_shared_judge_source_change_moves_every_owner_hash():
    from aiw_scoring.library import plain

    entries, snapshot, spec = load_entries(), load_snapshot(), shipped_rubric()
    definition = plain(spec.specification)
    definition["sources"]["del_choices"]["unique"] = False
    changed = replace(spec, specification=definition)
    for key in ("del_6", "del_9"):
        assert item_hash(entries[key], snapshot, changed) != item_hash(entries[key], snapshot, spec)


@pytest.mark.parametrize("key,section,id_key", [
    ("des_21", "description_contract", "id"),
    ("dil_10", "code_faults", "id"),
    ("des_18", "gap_flags", "fault"),
    ("del_12", "gate_effects", "gate"),
])
def test_gate_derivation_body_change_moves_item_hash(key, section, id_key):
    from aiw_scoring.library import plain

    entry, snapshot, spec = load_entries()[key], load_snapshot(), shipped_rubric()
    definition = plain(spec.specification)
    rows = definition["derivation"][section]
    if section == "description_contract":
        rows = rows["faults"]
    rule = next(row for row in rows if row[id_key] == key)
    rule["effect"] = {"kind": "information"}
    if section == "gate_effects":
        rule["effect"] = {"kind": "block_level_5"}
    changed = replace(spec, specification=definition)
    assert item_hash(entry, snapshot, changed) != item_hash(entry, snapshot, spec)


def test_graded_step_change_does_not_change_sibling_hashes():
    entries, snapshot, spec = load_entries(), load_snapshot(), shipped_rubric()
    before = {key: item_hash(entries[key], snapshot, spec) for key in ("dis_8", "dis_9", "dis_10")}
    assert entries["dis_10"]["item"] == {"id": "dis_10", "predicate": "all_closed_nonempty"}
    assert entries["dis_10"]["parent_id"] == "dis_8_10"
    assert entries["dis_10"]["points_per_step"] == 1
    entries["dis_10"]["item"]["predicate"] = "any_closed"
    after = {key: item_hash(entries[key], snapshot, spec) for key in before}
    assert after["dis_10"] != before["dis_10"]
    assert after["dis_8"] == before["dis_8"]
    assert after["dis_9"] == before["dis_9"]


def test_supplied_opportunity_text_keeps_every_snapshot_item_hash():
    entries, snapshot, spec = load_entries(), load_snapshot(), shipped_rubric()
    for key, entry in entries.items():
        assert entry["opportunity_need"] != "?"
        changed = deepcopy(entry)
        changed["opportunity_need"] = "?"
        assert item_hash(entry, snapshot, spec) == item_hash(changed, snapshot, spec)
        assert item_hash(entry, snapshot, spec) == snapshot["items"][key]
