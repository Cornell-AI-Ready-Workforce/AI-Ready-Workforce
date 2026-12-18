"""Step schema fields, wire metadata, compilation and reversible question-ID encoding."""

import json
from copy import deepcopy

Q_TO_STEP = dict(zip(("Q1", "Q2", "Q3", "Q4"), ("1_2", "2_3", "3_4", "4_5"), strict=True))
STEP_ENUM_PATH = ("properties", "cannot_assess_steps", "items", "properties", "step", "enum")


def schema_fields(node) -> set[str]:
    if isinstance(node, list):
        return set().union(*(schema_fields(x) for x in node))
    if not isinstance(node, dict):
        return set()
    if "$ref" in node and (not isinstance(node["$ref"], str) or not node["$ref"].startswith("#")):
        raise ValueError("schemas must contain only internal references")
    return set(node.get("properties", {})).union(*(schema_fields(x) for x in node.values()))


def wire_schema(schema):
    """Remove top-level local metadata without changing the stored schema."""
    return {key: value for key, value in schema.items() if not key.startswith("x-")}


def q_schema(schema):
    node = schema
    for key in STEP_ENUM_PATH:
        if not isinstance(node, dict) or key not in node:
            return False
        node = node[key]
    return isinstance(node, list) and len(node) == 4 and set(node) == set(Q_TO_STEP)


def question_ids(data, schema, *, to_wire=False):
    """Translate only the cannot-assess step field, only for a Q-enum schema."""
    if not q_schema(schema):
        return data
    result = deepcopy(data)
    mapping = {v: k for k, v in Q_TO_STEP.items()} if to_wire else Q_TO_STEP
    for entry in result.get("cannot_assess_steps", []):
        entry["step"] = mapping.get(entry["step"], entry["step"])
    return result


def compile_prompt(schema, instructions):
    from aiw_scoring.library_runtime import compiled_validator

    fields = schema_fields(schema)
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise ValueError("schema must describe a dimension object")
    try:
        validate = compiled_validator(schema)
    except Exception as exc:
        raise ValueError("schema does not compile") from exc
    return dict(instructions=instructions, schema=schema, validate=validate, fields=fields)


if __name__ == "__main__":
    import sys

    raw = sys.stdin.buffer.read()
    schema = json.loads(raw)
    wire = wire_schema(schema)
    sys.stdout.buffer.write(raw if wire == schema else json.dumps(wire).encode("utf-8"))
