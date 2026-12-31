"""Snapshot selection and source ownership shared by assembly and scoring."""

import hashlib

from aiw_scoring.library_runtime import (
    CANDIDATE_DRAFTS,
    LIBRARY_SNAPSHOT_PATH,
    choice_of,
    definitions,
    runtime,
)
from aiw_scoring.rubric import DIMENSIONS, RubricError

GATE_PARENTS = {"dil_5": "dil_4", "dil_10": "dil_4"}


def gate_parents(snapshot):
    return {} if snapshot["id"] == "s4" else GATE_PARENTS


def library_choice(spec):
    return choice_of(spec)


def snapshot_for(choice=None):
    return definitions(choice)[0]


def library_choice_for(resolved) -> dict:
    """Build a library selection from a compiled unit's scored steps and required gates."""
    from aiw_scoring.library import library_root, load_snapshot, sha
    from aiw_scoring.score_versions_chunks import step_tiers

    contract = resolved.rubric.specification.get("derivation", {}).get("candidates_contract")
    if contract:
        for name in CANDIDATE_DRAFTS:
            snapshot = load_snapshot(name)
            if snapshot["generation_plan"] == contract["generation"]:
                break
        else:
            raise RubricError("unit_library_plan_mismatch")
    else:
        snapshot = snapshot_for()
    parents = gate_parents(snapshot)
    chosen = set(step_tiers(resolved.rubric))
    chosen.update(row["id"] for row in resolved.rubric.specification["gates"]
                  if row["id"] not in parents or parents[row["id"]] in chosen)
    resource = library_root() / "snapshots" / f"{snapshot['id']}.json"
    return {
        "snapshot": {"file": LIBRARY_SNAPSHOT_PATH.format(name=snapshot["id"]),
                     "block": "document", "sha256": sha(resource.read_bytes())},
        "items": {item: digest for item, digest in snapshot["items"].items() if item in chosen},
    }


def select_library(value, dimensions=DIMENSIONS):
    """Check a unit's library choice. definitions() checks that the choice carries only items
    and gates of the unit's declared dimensions (L760) and the fixed Discernment set. A gate is
    required only when the unit declares its dimension."""
    choice = value.get("library", value.get("derivation", {}).get("library"))
    if choice is None:
        return None
    if "exclude_items" in value.get("derivation", {}):
        raise RubricError("unit_library_exclude_conflict")
    snapshot, entries = definitions(choice, dimensions)
    from aiw_scoring.library_bodies import fixed_exclusions

    chosen = set(choice["items"])
    for item in snapshot["entry_order"]:
        entry = entries[item]
        if item not in snapshot["items"] or entry["kind"] not in ("gate", "code_fault"):
            continue
        parent = gate_parents(snapshot).get(item)
        if parent is not None:
            if (item in chosen) != (parent in chosen):
                raise RubricError(f"unit_gate_parent_missing:{item}")
        elif item not in chosen and entry["dimension"] in dimensions:
            raise RubricError(f"unit_gate_required:{item}")
    value["gates"] = [row for row in value["gates"] if row["id"] in chosen]
    return set(snapshot["items"]) - chosen | fixed_exclusions(value, snapshot, entries)


def check_unit_library(spec):
    choice = library_choice(spec)
    if choice is None:
        return
    from aiw_scoring.rubric_generation import generation_plan, selected_bytes

    state = runtime(spec)
    snapshot = state.snapshot
    plans = [row for row in spec.specification["templates"] if row["kind"] == "generation"]
    if (len(plans) != 1
            or hashlib.sha256(spec.templates[plans[0]["id"]]).hexdigest()
            != snapshot["generation_plan"]["sha256"]):
        raise RubricError("unit_library_plan_mismatch")
    # Resolve every pinned owner reference now, before requests can be built.
    generation_plan(spec)
    for pieces in snapshot["layout"].values():
        for piece in pieces:
            selected_bytes(spec, piece["section"])
    entries = state.entries
    for item in choice["items"]:
        tier = entries[item]["tier"]
        if tier is not None and dict(spec.tiers.get(item, {})) != tier:
            raise RubricError(f"unit_item_tier_mismatch:{item}")
    base_for(spec)


def selected_sources(spec):
    choice = library_choice(spec)
    if choice is None:
        return set(spec.specification["sources"])
    return runtime(spec).sources


def judge_sources(spec, dimension, facts):
    from aiw_scoring.rubric_generation import trigger_on

    selected = selected_sources(spec)
    triggers = source_triggers(spec)
    return {name: row for name, row in spec.specification["sources"].items()
            if name in selected and row["dimension"] in (dimension, "all")
            and row["origin"] == "judge"
            and any(trigger_on(value, facts)
                    for value in triggers.get(name, (row["activation"],)))}


def trigger_fields():
    from aiw_scoring.library import load_entries

    return {entry["trigger"]["facts_field"] for entry in load_entries().values()
            if entry["trigger"] is not None}


def validator_key(spec, facts):
    from aiw_scoring.rubric_generation import trigger_on

    state = runtime(spec)
    return state.key, tuple((value, trigger_on(value, facts)) for value in state.conditions)


def source_triggers(spec):
    return runtime(spec).source_triggers if library_choice(spec) is not None else {}


def item_triggers(spec):
    return runtime(spec).item_triggers if library_choice(spec) is not None else {}


def base_for(spec):
    """Give base admission and derivation the unit's actual judge contract."""
    if library_choice(spec) is None:
        return spec.base
    from dataclasses import replace

    from aiw_scoring.rubric import _freeze
    from aiw_scoring.rubric_derivation import thaw

    state = runtime(spec)
    if state.base is not None:
        return state.base
    base = spec.base
    value = thaw(base.specification)
    selected = selected_sources(spec)
    choice = library_choice(spec)
    chosen = set(choice["items"])
    rules = spec.specification["derivation"]
    from aiw_scoring.library_judged import selected_ids

    needed = {row["unknown_from"] for row in rules["items"]
              if row["id"] in chosen and "unknown_from" in row}
    kept = chosen | needed | selected_ids(spec)
    value["items"] = [row for row in value["items"] if row["id"] in kept
                      or any(step["id"] in kept for step in row["reduce"].get("steps", ()))]
    for row in value["items"]:
        if (row["kind"] == "graded"
                and row["dimension"] not in state.snapshot.get("fixed_dimensions", ())):
            row["reduce"]["steps"] = [step for step in row["reduce"]["steps"] if step["id"] in kept]
            reduction = row["reduce"]
            reduction["points_possible"] = len(reduction["steps"]) * reduction["points_per_step"]
    value["gates"] = [row for row in value["gates"] if row["id"] in kept]
    value["records"] = [row for row in value["records"]
                        if value["sources"][row["source"]]["origin"] != "judge"
                        or row["source"] in selected]
    value["library"] = thaw(choice)
    state.base = replace(base, specification=_freeze(value))
    runtime(state.base)
    return state.base


def overlay_for(spec, facts):
    if library_choice(spec) is None:
        return spec
    from dataclasses import replace

    from aiw_scoring.rubric import _freeze
    from aiw_scoring.rubric_derivation import thaw

    state = runtime(spec)
    key = validator_key(spec, facts)
    if key in state.overlays:
        return state.overlays[key]
    value = thaw(spec.specification)
    choice = library_choice(spec)
    from aiw_scoring.library_bodies import fixed_exclusions
    from aiw_scoring.library_triggers import trigger_on

    rules = value["derivation"]
    inactive = {item for item, condition in item_triggers(spec).items()
                if not trigger_on(condition, facts) and state.entries[item]["kind"] != "gate"}
    chosen = set(choice["items"]) - inactive
    rules["items"] = [row for row in rules["items"] if row["id"] in chosen]
    rules["code_faults"] = [row for row in rules.get("code_faults", ())
                            if row["id"] in chosen]
    fixed = fixed_exclusions(spec.base.specification, state.snapshot, state.entries)
    rules["exclude_items"] = sorted((set(state.snapshot["items"]) - chosen) | fixed)
    state.overlays[key] = replace(spec, specification=_freeze(value))
    return state.overlays[key]
