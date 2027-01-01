"""The single prompt and answer-schema assembly path for every scoring unit."""

import fastjsonschema

from aiw_scoring.library_judged import prompt_insert, schema_insert
from aiw_scoring.library_layout import refine, slot_text
from aiw_scoring.library_runtime import compiled_validator, runtime
from aiw_scoring.library_selection import (
    item_triggers,
    judge_sources,
    library_choice,
    selected_sources,
    source_triggers,
)
from aiw_scoring.rubric import RubricError, read_json
from aiw_scoring.rubric_generation import active, generation_plan, selected_bytes, trigger_on


def assemble(spec, pieces=None, facts=None, selected=None):
    from aiw_scoring.prompts import calculation_fields, fill_calculation_slot

    if facts is None:
        facts = {}
    if selected is None:
        selected = selected_sources(spec)
    choice = library_choice(spec)
    if pieces is None:
        if choice is not None:
            pieces = runtime(spec).snapshot["layout"]
        else:
            try:
                pieces = refine(spec, set(spec.specification["sources"]))
            except KeyError as exc:
                raise RubricError("generation_reference_missing") from exc
    effective = activation_facts(spec, facts, selected)
    enabled = set().union(*(judge_sources(spec, dim, facts) for dim in generation_dimensions(spec)))
    enabled &= selected
    result = {}
    for dimension, rows in pieces.items():
        snapshot = runtime(spec).snapshot if choice else {}
        fixed = snapshot.get("fixed_dimensions", ())
        dimension_facts = facts if dimension in fixed else effective
        if (dimension == "discernment" and snapshot.get("id") == "s4"
                and "dil_4" not in choice["items"]):
            dimension_facts = effective
        # P6 and P7 describe protected facts and scope without requesting a removal list.
        gates_only = (dimension == "diligence" and choice and "dil_5" in choice["items"]
                      and "dil_4" not in choice["items"] and active("must_not_share", facts))
        parts = []
        for index, piece in enumerate(rows):
            addition = prompt_insert(spec, dimension, index)
            if addition:
                parts.append(addition)
            if gates_only and piece["section"].get("block") in ("P6", "P7"):
                parts.append(selected_bytes(spec, piece["section"]))
                continue
            # Each of these blocks immediately precedes its unprotected variant.
            if gates_only and index and rows[index - 1]["section"].get("block") in ("P6", "P7"):
                continue
            if not active(piece["section"]["when"], dimension_facts):
                continue
            if piece["owners"] and not set(piece["owners"]) & enabled:
                continue
            raw = selected_bytes(spec, piece["section"])
            if (piece["section"].get("prose") == "description_d16"
                    and spec.specification.get("description_without_discernment")):
                # P2 is a separate piece between the two headings in protected units.
                source = spec.prose["description_d16"]
                start = source.index(b"Fixes and new directions (Description and Discernment)")
                end = source.index(b"Limits on the AI (Description and Delegation):", start)
                raw = raw.replace(source[start:end], spec.prose["description_no_discernment"])
            parts.append(slot_text(raw, enabled) if piece["kind"] == "slot" else raw)
        if not parts:
            raise RubricError("generation_empty_dimension")
        text = b"".join(parts)
        result[dimension] = fill_calculation_slot(text, calculation_fields(spec))
    return result


def generation_dimensions(spec):
    return [row["dimension"] for row in generation_plan(spec)["dimensions"]]


def activation_facts(spec, facts, selected):
    effective = dict(facts)
    triggers = source_triggers(spec)
    for field, conditions in triggers.items():
        if field in selected:
            for condition in conditions:
                active(condition, facts)  # Preserve the strict list-type refusal.
    if "dil_unshared_removals" in triggers:
        conditions = triggers["dil_unshared_removals"]
        enabled = any(active(condition, facts) for condition in conditions)
        effective["must_not_share"] = [True] if enabled else []
    if "dil_unshared_removals" not in selected:
        effective["must_not_share"] = []
    return effective


def _insert(values, anchor, value):
    if values.count(anchor) != 1 or value in values:
        raise RubricError("generation_schema_anchor")
    values.insert(values.index(anchor) + 1, value)


def schemas(spec, facts, selected=None, removed=None, *, rows=False):
    if rows:
        return {row["dimension"]: read_json(spec.templates[row["id"]])
                for row in spec.specification["templates"] if row["kind"] == "rows"}
    plan = generation_plan(spec)
    effective = activation_facts(spec, facts, selected_sources(spec))
    result = {}
    for dimension in plan["dimensions"]:
        dim = dimension["dimension"]
        try:
            schema = read_json(spec.templates[dimension["wire"]])
        except KeyError as exc:
            raise RubricError("generation_wire_missing") from exc
        for section in plan["schema_sections"]:
            if section["dimension"] != dim or not active(section["when"], effective):
                continue
            definition = read_json(selected_bytes(spec, section["definition"]))
            description = read_json(selected_bytes(spec, section["description"]))
            if not isinstance(definition, dict) or not isinstance(description, str):
                raise RubricError("generation_schema_fragment")
            field = section["field"]
            names = list(schema["properties"])
            _insert(names, section["after"], field)
            if names[names.index(field) + 1 : names.index(field) + 2] != [section["before"]]:
                raise RubricError("generation_schema_anchor")
            schema["properties"][field] = definition
            schema["properties"] = {name: schema["properties"][name] for name in names}
            _insert(schema["required"], section["after"], field)
            unknown = schema["properties"]["cannot_assess_items"]["items"]["properties"]["item"]
            _insert(unknown["enum"], section["unknown_after"], section["unknown_item"])
            schema["description"] = description
        schema_insert(spec, dim, schema)
        sources = set(judge_sources(spec, dim, facts))
        if selected is not None:
            sources &= selected
        required, properties = set(schema["required"]), set(schema["properties"])
        if ((library_choice(spec) is None and (sources != properties or sources != required))
                or not sources <= properties or not sources <= required):
            raise RubricError(f"generation_source_inventory: {dim}")
        # Rebuild these containers from the selected source inventory. Preserve
        # pinned ordering because it is part of the frozen transport contract.
        schema["required"] = [name for name in schema["required"] if name in sources]
        schema["properties"] = {
            name: value for name, value in schema["properties"].items() if name in sources
        }
        choice = library_choice(spec)
        absent = set(runtime(spec).snapshot["items"]) - set(choice["items"]) if choice else set()
        absent |= {item for item, condition in item_triggers(spec).items()
                   if not trigger_on(condition, facts)}
        absent |= set(removed or ())
        if absent:
            enum = schema["properties"]["cannot_assess_items"]["items"]["properties"]["item"]
            enum["enum"] = [item for item in enum["enum"] if item not in absent]
        try:
            compiled_validator(schema)
        except fastjsonschema.JsonSchemaException as exc:
            raise RubricError("generation_schema_invalid") from exc
        result[dim] = schema
    return result

