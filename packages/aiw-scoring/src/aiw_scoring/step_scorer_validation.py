"""Validate a steps version 6 judge answer against its schema and the draft rules."""

import json

import fastjsonschema

from aiw_scoring.step_schema import question_ids


def validate_content(
    content: str,
    dim: str,
    prompt: dict,
    facts: dict,
    failure_context: dict,
    steps_version: int = 6,
    *,
    scorer: str | None = None,
) -> tuple[dict | None, list]:
    """``scorer`` names the steps_v6 validation revision; it is required."""
    if steps_version != 6:
        raise ValueError("unsupported steps version")
    from aiw_scoring.step_library_v6 import effective_prompt

    prompt = effective_prompt(prompt, dim, facts)
    data, errors = parse_content(content, prompt)
    if errors:
        return None, errors
    from aiw_scoring.step_validation_v6 import validate_v6

    data, errors = validate_v6(dim, data, facts, failure_context, prompt=prompt, scorer=scorer)
    return (None, errors) if errors else (data, [])


def parse_content(content, prompt):
    """Admit only the advertised wire and give repair errors safe field names."""
    try:
        data = json.loads(content)
    except ValueError, TypeError:
        return None, [{"field": "$", "error": "invalid_json"}]
    try:
        prompt["validate"](data)
    except fastjsonschema.JsonSchemaValueException as exc:
        path = [x if x in prompt["fields"] or x.isdigit() else "$" for x in exc.path[1:]]
        field = ".".join(path) or "$"
        if exc.rule == "required" and isinstance(exc.value, dict):
            return None, [
                {"field": f"{field}.{name}", "error": "required"}
                for name in exc.rule_definition
                if name not in exc.value
            ]
        return None, [{"field": field, "error": f"schema:{exc.rule}"}]
    return question_ids(data, prompt["schema"]), []
