"""Resolve the inert assembly plan against authenticated rubric bytes."""

from aiw_scoring.library_triggers import trigger_field, trigger_on
from aiw_scoring.rubric import DIMENSIONS, RubricError, _block, read_json


def generation_plan(spec):
    plans = [row for row in spec.specification["templates"] if row["kind"] == "generation"]
    if len(plans) != 1:
        raise RubricError("generation_plan_required")
    plan = read_json(spec.templates[plans[0]["id"]])
    dimensions = [row["dimension"] for row in plan["dimensions"]]
    if sorted(dimensions) != sorted(DIMENSIONS):
        raise RubricError("generation_dimensions_mismatch")
    return plan


def active(condition, facts):
    field = trigger_field(condition)
    if condition != "always" and not isinstance(facts.get(field, []), list):
        raise RubricError("generation_activation_requires_list")
    return trigger_on(condition, facts)


def selected_bytes(spec, reference):
    """Ranges are byte offsets within an already hash-authenticated document."""
    collection, key = ("prose", "prose") if "prose" in reference else ("templates", "template")
    try:
        raw = getattr(spec, collection)[reference[key]]
    except KeyError as exc:
        raise RubricError("generation_reference_missing") from exc
    if "block" in reference:
        return _block(raw, reference["block"])
    start, end = reference["range"]
    if not 0 <= start < end <= len(raw):
        raise RubricError("generation_range_invalid")
    return raw[start:end]
