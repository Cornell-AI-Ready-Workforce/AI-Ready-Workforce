"""Select scored items without changing their predicates, tiers or level thresholds."""

from aiw_scoring.rubric import DIMENSIONS, RubricError


def item_ids(rows):
    return {key for row in rows for key in
            (row["id"], *(step["id"] for step in row["reduce"].get("steps", ())))}


def select_items(value, excluded, dimensions=DIMENSIONS):
    """Remove excluded items. The floor and the item minimum hold only for the unit's
    declared ``dimensions`` (L760); a dimension it does not declare is not scored."""
    from aiw_scoring.library_selection import select_library

    library_excluded = select_library(value, dimensions)
    if library_excluded is not None:
        excluded = library_excluded & item_ids(value["items"])
    if not excluded:
        return
    if excluded - item_ids(value["items"]):
        raise RubricError("unit_exclude_items_unknown")
    floor = value["level_rule"]["floor"]["item"]
    if floor in excluded and any(row["dimension"] in dimensions for row in value["items"]
                                 if floor in item_ids([row])):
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
    for dimension in DIMENSIONS:
        count = sum(len(row["reduce"].get("steps", ())) or 1
                    for row in selected if row["dimension"] == dimension)
        if dimension in dimensions and count < 4:
            raise RubricError("unit_dimension_items_minimum")
    value["items"] = selected


def check_declared_rows(rows, dimensions):
    """A unit that names fewer than the 4 dimensions (L760) carries no item or gate row of
    another dimension, by any path; the code names the first such row. A unit with all four,
    or with no key, never meets this check."""
    if frozenset(dimensions) == frozenset(DIMENSIONS):
        return
    for row in rows:
        if row["dimension"] not in dimensions:
            raise RubricError(f"unit_item_dimension_undeclared:{row['id']}")
