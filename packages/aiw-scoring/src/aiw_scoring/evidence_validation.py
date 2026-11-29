"""Rubric-driven admission before evidence correction.

Validation and direct derivation remain separate boundaries. Validation reports
legacy error codes, while direct derivation preserves marker reconciliation
refusals. Actor contracts reject evidence; they never silently filter it.
"""

import re
from threading import Lock

import fastjsonschema

from aiw_scoring.candidates_final import uses_hand_edits
from aiw_scoring.evidence_admission import actor_errors, membership_errors, semantic_errors
from aiw_scoring.evidence_markers import marker_errors, marker_field
from aiw_scoring.library_runtime import compiled_validator
from aiw_scoring.library_selection import base_for, judge_sources, validator_key
from aiw_scoring.rubric_schemas import generate_schemas

_VALIDATORS = {}
_VALIDATORS_LOCK = Lock()


def sources_for(spec, dimension, facts):
    return judge_sources(spec, dimension, facts)


def _validator(spec, dimension, facts):
    key = validator_key(spec, facts)
    with _VALIDATORS_LOCK:
        if key not in _VALIDATORS:
            if len(_VALIDATORS) >= 32:
                _VALIDATORS.pop(next(iter(_VALIDATORS)))
            _VALIDATORS[key] = {
                dim: compiled_validator(schema)
                for dim, schema in generate_schemas(spec, facts).items()
            }
        return _VALIDATORS[key][dimension]


def _act_refs(value, source_names, field=""):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _act_refs(child, source_names, key)
    elif isinstance(value, list):
        for child in value:
            yield from _act_refs(child, source_names, field)
    elif isinstance(value, str) and value and not (field == "closed_by" and value == "open"):
        keys = {
            "acts",
            "after",
            "decided_by",
            "handed_with_basis",
            "held_for_person",
            "ai_act",
            "person_act",
            "act",
            "raised_by",
            "reported_by",
            "failed_turn",
            "closed_by",
            "ref",
            "result",
            "process",
            "test",
        }
        if field in keys | source_names or (
            field == "basis" and re.fullmatch(r"[MPARFDSXC][0-9]*", value)
        ):
            yield field, value


def validate_evidence(spec, dimension, data, facts, context, ids=None):
    """Return the unchanged answer and ordered ``field``/``error`` admission rows."""
    if spec.base is not None:
        rules = spec.specification.get('derivation', {})
        if (uses_hand_edits(rules.get('candidates_contract', {}).get('builder'), dimension)
                and 'dis_hand_edits' in data):
            # L670 code evidence is not a field in the unchanged legacy answer wire.
            fields = dict(data)
            edits = fields.pop('dis_hand_edits')
            _, errors = validate_evidence(base_for(spec), dimension, fields, facts, context, ids)
            if errors:
                return data, errors
            allowed = context.get('packet_ids', context['act_positions'])
            if (not isinstance(edits, list) or any(
                    not isinstance(row, dict) or row.keys() != {'act'}
                    or not isinstance(row['act'], str)
                    or row['act'] not in allowed
                    or context['act_kinds'].get(row['act']) != 'person_edit' for row in edits)):
                return data, [dict(field='dis_hand_edits', error='invalid_hand_edit_evidence')]
            return data, errors
        return validate_evidence(base_for(spec), dimension, data, facts, context, ids)
    try:
        _validator(spec, dimension, facts)(data)
    except fastjsonschema.JsonSchemaValueException as exc:
        return data, [dict(field=".".join(exc.path[1:]) or "$", error=f"schema:{exc.rule}")]
    for key in ("act_positions", "act_kinds", "failed_turns", "case", "code_facts"):
        if context is None or key not in context:
            return data, [dict(field="$", error=f"missing_{key}")]
    sources = sources_for(spec, dimension, facts)
    for name, row in sources.items():
        if row["wire"] == "writes":
            if not isinstance(data[name], dict):
                return data, [dict(field=name, error="schema:type")]
            if not {"answer", "acts"} <= data[name].keys():
                return data, [dict(field=name, error="schema:required")]
    allowed = set(context.get("packet_ids", context["act_positions"]) if ids is None else ids)
    allowed.update(context.get("missing_final_refs", []))
    allowed.update(context.get("missing_refs", []))
    errors = []
    act_lists = {name for name, row in sources.items() if row["wire"] == "act_ids"}
    for field, ref in _act_refs(data, act_lists):
        if (
            field == "closed_by"
            and ref == "unknown"
            and any(row["wire"] == "issues" for row in sources.values())
        ):
            continue
        if ref not in allowed:
            errors.append(dict(field=field, error="unknown_packet_id"))
        elif field != "ref" and not re.fullmatch(r"[MARFDS]\d*", ref):
            if not (field in ("after", "failed_turn") and re.fullmatch(r"X\d+", ref)):
                errors.append(dict(field=field, error="invalid_act_id"))
    markers = marker_field(spec)
    for i, entry in enumerate(data[markers]):
        if entry["reason"] == "absent_record" and not entry["ref"].startswith("MISSING:"):
            errors.append(dict(field=f"{markers}.{i}.ref", error="invalid_missing_ref"))
        if entry["reason"] == "ai_turn_failed" and not re.fullmatch(r"X\d+", entry["ref"]):
            errors.append(dict(field=f"{markers}.{i}.ref", error="invalid_failure_ref"))
    errors.extend(membership_errors(sources, data, facts))
    errors.extend(actor_errors(spec, sources, data, context))
    errors.extend(semantic_errors(spec, sources, data, facts, context, allowed))
    if not errors:
        errors.extend(marker_errors(spec, dimension, data, facts, context))
    return data, [{key: error[key] for key in ("field", "error")} for error in errors]
