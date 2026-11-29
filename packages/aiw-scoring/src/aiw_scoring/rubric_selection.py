"""Select scored items without changing their predicates, tiers or level thresholds."""

from aiw_scoring.rubric import RubricError


def item_ids(rows):
    return {key for row in rows for key in
            (row["id"], *(step["id"] for step in row["reduce"].get("steps", ())))}


def select_items(value, excluded):
    from aiw_scoring.library_selection import select_library

    library_excluded = select_library(value)
    if library_excluded is not None:
        excluded = library_excluded & item_ids(value["items"])
    if not excluded:
        return
    if excluded - item_ids(value["items"]):
        raise RubricError("unit_exclude_items_unknown")
    if value["level_rule"]["floor"]["item"] in excluded:
        raise RubricError("unit_exclude_items_floor")
    selected = []
    for row in value["items"]:
        if row["id"] in excluded:
            continue
        if row["kind"] == "graded":
            steps = [step for step in row["reduce"]["steps"] if step["id"] not in excluded]
            if not steps:
                continue
            row["reduce"]["steps"] = steps
            row["reduce"]["points_possible"] = len(steps) * row["reduce"]["points_per_step"]
        selected.append(row)
    for dimension in ("description", "delegation", "discernment", "diligence"):
        count = sum(len(row["reduce"].get("steps", ())) or 1
                    for row in selected if row["dimension"] == dimension)
        if count < 4:
            raise RubricError("unit_dimension_items_minimum")
    value["items"] = selected
