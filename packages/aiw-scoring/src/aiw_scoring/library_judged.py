"""Compile and assemble unit-owned, pinned binary act-list items (L618)."""

import re
from dataclasses import replace
from typing import Never

import fastjsonschema

from aiw_scoring.library_runtime import definitions
from aiw_scoring.rubric import RubricError, _freeze, _pin, read_json
from aiw_scoring.step_fields_v6 import FIELD_ITEMS

ROLES = ("text", "field", "output_line")


def judged_rows(data):
    return [row for row in data.get("items", ()) if "judge" in row]


def unit_roles(data):
    return {pin["file"] for row in judged_rows(data) for pin in row["judge"].values()}


def _refuse(code, row) -> Never:
    raise RubricError(f"{code}:{row['id']}", location=row["id"])


def _text(raw, role, row):
    text = raw.decode("utf-8")
    if not text.endswith("\n") or text.endswith("\n\n") or "\r" in text:
        _refuse("judged_text_newline", row)
    text = text[:-1]
    if role != "text" and "\n" in text:
        _refuse("judged_text_shape", row)
    if role == "text" and len(raw) >= 2500:
        _refuse("judged_text_size", row)
    return text


def _property(raw, row, base, wire, number):
    try:
        prop = read_json(raw)
        if not isinstance(prop, dict):
            _refuse("judged_property_invalid", row)
        fastjsonschema.compile(prop, use_default=False)
    except (RubricError, fastjsonschema.JsonSchemaException, TypeError, ValueError):
        _refuse("judged_property_invalid", row)
    description = prop.get("description")
    if not isinstance(description, str):
        _refuse("judged_property_description", row)
    if len(description) >= 500:
        _refuse("judged_property_size", row)
    if (not description.startswith(f"Item {number}: acts that")
            or not description.endswith("Empty when no act does this.")):
        _refuse("judged_property_description", row)
    # Reuse the pinned wire, including its nested descriptions; author no schema text.
    dimension, field = (("description", "des_goal") if wire == "act_ids"
                        else ("discernment", "dis_reasoned"))
    template = next(r for r in base.specification["templates"]
                    if r["kind"] == "wire" and r["dimension"] == dimension)
    expected = read_json(base.templates[template["id"]])["properties"][field]
    if {k: v for k, v in prop.items() if k != "description"} != {
            k: v for k, v in expected.items() if k != "description"}:
        _refuse("judged_property_shape", row)
    return prop


def _references(text):
    for match in re.finditer(
        r"\bitems?\s+([0-9]+(?:(?:,\s*(?:(?:and|or)\s+)?|"
        r"\s+(?:and|or|to|through)\s+|\s*[-–]\s*)[0-9]+)*)",
        text, re.IGNORECASE,
    ):
        yield from (int(number) for number in re.findall(r"[0-9]+", match[1]))
        for start, end in re.findall(
            r"([0-9]+)(?:\s+(?:to|through)\s+|\s*[-–]\s*)([0-9]+)",
            match[1], re.IGNORECASE,
        ):
            first, last = sorted((int(start), int(end)))
            yield from range(first, last + 1)


def compile_item(base, value, policies, data, row, root, receipts, tiers, dimensions):
    """Add one regular source/item row, preserving the unit files as authenticated data.

    The library choice loads with the unit's declared dimensions (L760), so its rules refuse
    here at the same step as for a unit without the field."""
    name, dim, source = row["id"], row["dimension"], row["source"]
    match = re.fullmatch(r"(des|del|dis|dil)_([1-9][0-9]*)", name)
    taken = {r["id"] for section in ("items", "gates", "records") for r in value[section]}
    if (match is None or match[1] != dim[:3] or int(match[2]) < 101 or name in taken
            or sum(r["id"].rsplit("_", 1)[-1] == match[2] for r in judged_rows(data)) != 1):
        _refuse("judged_id", row)
    number = match[2]
    if name in data.get("exclude_items", ()):
        _refuse("judged_item_excluded", row)
    if source in value["sources"]:
        _refuse("judged_source_reused", row)
    if source in FIELD_ITEMS or source in taken or source in value["migrations"]["retired_ids"]:
        _refuse("judged_field_reused", row)
    if not re.fullmatch(re.escape(dim[:3]) + r"_[a-z][a-z0-9_]*", source):
        _refuse("judged_field", row)
    profile = "act_ids_none_person" if dim == "description" else "act_rows_none_person"
    if row["profile"] != profile:
        _refuse("judged_source_profile", row)
    policy = policies["item_profiles"].get(row["policy"])
    if (policy is None or policy.get("reduce") != {"kind": "nonempty"}
            or policy["applicability"] != "always" or policy["activation"] != "always"
            or (dim == "description"
                and row["policy"] != "nonempty_standard_pending_then_majority")):
        _refuse("judged_item_profile", row)
    if name not in tiers:
        _refuse("judged_tier_missing", row)
    raw = {}
    for role in ROLES:
        pin = row["judge"][role]
        if not hasattr(root, "outside") or pin["file"] not in root.outside:
            _refuse("judged_file_not_unit", row)
        raw[role] = _pin(root, pin, receipts)
    texts = {role: _text(raw[role], role, row) for role in ROLES if role != "field"}
    lines = texts["text"].split("\n")
    heading = re.fullmatch(rf"### Item {number}\. (.+) \({re.escape(source)}\)", lines[0])
    if (heading is None
            or any(line.startswith("#") for line in lines[1:])):
        _refuse("judged_heading", row)
    if (len(lines) < 3 or lines[1] != "" or any(not line.strip() for line in lines[2:])
            or not lines[2].startswith("List each act")
            or not lines[2].endswith(f"For the cannot-assess list, this item is {name}.")):
        _refuse("judged_text_shape", row)
    wire = policies["source_profiles"][profile]["wire"]
    form = "a list of act ids." if wire == "act_ids" else "act, one act id per entry."
    if texts["output_line"] != f"- {source} (item {number}): {form}":
        _refuse("judged_output_line", row)
    prop = _property(raw["field"], row, base, wire, number)
    choice = data.get("library")
    candidates = {r["id"] for section in ("items", "gates") for r in value[section]
                  if r["dimension"] == dim}
    candidates |= {s["id"] for r in value["items"] if r["dimension"] == dim
                   for s in r["reduce"].get("steps", ())}
    chosen = set(choice["items"]) & candidates if choice else candidates
    chosen -= set(data.get("exclude_items", ())) | set(data["remove_gates"])
    chosen |= {r["id"] for r in judged_rows(data) if r["dimension"] == dim}
    for reference in _references(texts["text"]):
        if f"{dim[:3]}_{reference}" not in chosen:
            _refuse("judged_item_reference", row)
    snapshot, _ = definitions(choice, dimensions)
    value.setdefault("judged_items", {})[name] = dict(
        dimension=dim, source=source, **texts, property=prop, title=heading[1])
    value.setdefault("judged_insert_points", {})[dim] = snapshot["insert_points"][dim]
    value["sources"][source] = dict(policies["source_profiles"][profile], dimension=dim)
    value["items"].append(dict(policy, id=name, dimension=dim, source=source, kind="binary"))


def scoring_base(base, value):
    """Run new act lists through the existing admission, correction and predicate path."""
    if not value.get("judged_items"):
        return base
    from aiw_scoring.rubric_derivation import thaw

    data = thaw(base.specification)
    ids = set(value["judged_items"])
    data["items"].extend(row for row in value["items"] if row["id"] in ids)
    for row in value["judged_items"].values():
        data["sources"][row["source"]] = value["sources"][row["source"]]
    for key in ("judged_items", "judged_insert_points"):
        data[key] = value[key]
    return replace(base, specification=_freeze(data))


def selected_ids(spec):
    return set(spec.specification.get("judged_items", {}))


def source_names(spec):
    return {row["source"] for row in spec.specification.get("judged_items", {}).values()}


def judged_item_titles(spec) -> dict[str, str]:
    """Heading titles authenticated and parsed when this rubric compiled."""
    return {name: row["title"] for name, row in spec.specification.get("judged_items", {}).items()}


def prompt_insert(spec, dimension, index):
    points = spec.specification.get("judged_insert_points", {}).get(dimension)
    if points is None:
        return b""
    rows = [row for row in spec.specification["judged_items"].values()
            if row["dimension"] == dimension]
    if index == points["judge"]["after_piece"] + 1:
        return ("\n\n".join(row["text"] for row in rows) + "\n\n").encode()
    if index == points["output"]["before_piece"]:
        return ("\n".join(row["output_line"] for row in rows) + "\n").encode()
    return b""


def schema_insert(spec, dimension, schema):
    points = spec.specification.get("judged_insert_points", {}).get(dimension)
    if points is None:
        return
    rows = [(name, row) for name, row in spec.specification["judged_items"].items()
            if row["dimension"] == dimension]
    from aiw_scoring.rubric_derivation import thaw

    for key in ("properties", "required"):
        names = list(schema[key])
        anchor = points[key]["after"]
        names[names.index(anchor) + 1:names.index(anchor) + 1] = [row["source"] for _, row in rows]
        if key == "properties":
            schema[key].update({row["source"]: thaw(row["property"]) for _, row in rows})
            schema[key] = {name: schema[key][name] for name in names}
        else:
            schema[key] = names
    enum = schema["properties"]["cannot_assess_items"]["items"]["properties"]["item"]["enum"]
    enum.extend(name for name, _ in rows)
