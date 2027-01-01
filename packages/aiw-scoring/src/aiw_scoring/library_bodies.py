"""Resolve engine-specific entry bodies without changing legacy hash inputs."""

from aiw_scoring.candidates_final import SIX_ITEMS
from aiw_scoring.rubric import RubricError


def resolve_body(entry, snapshot):
    entry = dict(entry)
    body_name = (snapshot or {}).get("entry_body")
    engine = entry.pop("engine", None)
    bodies = entry.pop("bodies", {})
    if engine is not None and engine != body_name:
        return None
    if body_name and entry["dimension"] in snapshot.get("fixed_dimensions", ()):
        if entry["id"] not in snapshot["items"]:
            return None
        if engine is None:
            if body_name not in bodies:
                raise RubricError(f"library_entry_body_missing:{entry['id']}")
            entry.update(bodies[body_name])
    if snapshot:
        if entry["id"] in snapshot.get("phrases", {}):
            entry["phrase"] = snapshot["phrases"][entry["id"]]
        if entry["id"] in snapshot.get("names", {}):
            entry["name"] = snapshot["names"][entry["id"]]
        if entry["id"] in snapshot.get("questions", {}):
            entry["question"] = snapshot["questions"][entry["id"]]
            source = f"schemas/library/snapshots/{snapshot['id']}.json"
            entry["policy"] = {**entry["policy"], "question_source": source}
    if snapshot and entry["id"] in snapshot.get("opportunity_needs", {}):
        entry["opportunity_need"] = snapshot["opportunity_needs"][entry["id"]]
    if entry["id"] == "dil_9" and snapshot and "source_exclusions" in snapshot:
        entry["item"] = dict(entry["item"], exclude=snapshot["source_exclusions"])
    if snapshot and snapshot["id"] == "s4":
        if (entry["dimension"] == "description"
                and "before_file" in entry["item"].get("filters", ())):
            entry["item"]["filters"].remove("before_file")
            del entry["policy"]["filters"]["before_file"]
            entry["policy"]["tier_profiles"] = []
        if entry["id"] == "des_21":
            entry["item"]["prose"] = "description_d16"
    return entry


def fixed_exclusions(value, snapshot, entries):
    from aiw_scoring.rubric_selection import item_ids

    excluded = set()
    for dimension in snapshot.get("fixed_dimensions", ()):
        required = {key for key in snapshot["items"] if entries[key]["dimension"] == dimension}
        actual = item_ids([row for row in value["items"] if row["dimension"] == dimension])
        excluded.update(actual - required)
    return excluded


def check_declared_items(snapshot, entries, choice, dimensions):
    """A unit that names its dimensions (L760) chooses only their items and gates; the code
    names the first other one in snapshot order."""
    chosen = set(choice["items"])
    for item in snapshot["entry_order"]:
        if item in chosen and entries[item]["dimension"] not in dimensions:
            raise RubricError(f"unit_item_dimension_undeclared:{item}")


def check_fixed_choice(snapshot, choice, *, required=False):
    """A fixed Discernment choice is all six items. A unit that does not declare
    Discernment (L760) chooses none; compile passes ``required`` for one that does."""
    if "discernment" in snapshot.get("fixed_dimensions", ()):
        chosen = {key for key in choice["items"] if key.startswith("dis_")}
        if chosen != SIX_ITEMS and (chosen or required):
            raise RubricError("unit_discernment_set_locked")
