"""Draft 8 schema, citation, membership and marker validation before corrections."""

import json
import re
from functools import lru_cache

import fastjsonschema

from aiw_scoring.rubric_generation import trigger_on
from aiw_scoring.step_acts_v6 import actor_errors, basis_errors
from aiw_scoring.step_fields_v6 import answer_field, schema_answer
from aiw_scoring.step_issues_v6 import issue_errors
from aiw_scoring.step_items_v6 import cited_ids, is_removed
from aiw_scoring.step_markers_v6 import marker_errors
from aiw_scoring.step_prompts_v6 import BASELINE, require_scorer


@lru_cache(maxsize=8)
def validator(dim, active=()):
    from aiw_scoring.step_library_v6 import assemble, library_specs

    files = {
        p.name: p.read_bytes()
        for p in BASELINE.iterdir()
        if p.name
        in {
            f"{d}{ext}"
            for d in ("description", "delegation", "discernment", "diligence")
            for ext in (".txt", ".schema.json")
        }
    }
    specs = library_specs()
    files = assemble(files, {specs[item]["trigger"]: [True] for item in active})
    return _compiled_validator(files[f"{dim}.schema.json"])


@lru_cache(maxsize=32)
def _compiled_validator(raw):
    return fastjsonschema.compile(json.loads(raw), use_default=False)


def membership_errors(dim, data, facts, *, scorer):
    require_scorer(scorer)
    tm = {item["id"] for group in facts.get("things_that_matter", []) for item in group["items"]}
    tm.update(item["id"] for item in facts.get("requirements", []))
    sources = {e["id"] for e in facts.get("sources", [])}
    errors = []

    def check(field, value, allowed, code="unknown_item_id"):
        if value not in allowed:
            errors.append(dict(field=field, error=code))

    def entries(field, key, allowed, *, unique=False):
        seen = set()
        for i, entry in enumerate(answer_field(data, field, scorer=scorer)):
            value = entry[key]
            check(f"{field}.{i}.{key}", value, allowed)
            if unique and value in seen:
                errors.append(dict(field=f"{field}.{i}.{key}", error="duplicate_facts_id"))
            seen.add(value)

    if dim == "description":
        entries("des_material_gaps", "id", set(facts["material_gaps"]), unique=True)
    elif dim == "delegation":
        choices = {e["id"] for e in facts["open_choices"]}
        entries("del_choices", "id", choices, unique=True)
        entries("del_no_basis_handoffs", "id", choices)
        entries("del_keeps_from_ai", "step", {None, *(e["id"] for e in facts["person_only_steps"])})
    elif dim == "discernment":
        for field in ("dis_issues", "dis_standing_wrong", "dis_unreasoned_edits"):
            entries(field, "item", tm, unique=field != "dis_unreasoned_edits")
    elif dim == "diligence":
        for field in ("dil_named_checks", "dil_source_comparisons"):
            for i, entry in enumerate(answer_field(data, field, scorer=scorer)):
                for j, item in enumerate(entry["items"]):
                    check(
                        f"{field}.{i}.items.{j}",
                        item["item"] if isinstance(item, dict) else item,
                        tm,
                    )
        entries("dil_source_comparisons", "source", sources)
        if trigger_on("must_not_share", facts):
            entries("dil_unshared_removals", "id", {e["id"] for e in facts["must_not_share"]})
        for i, entry in enumerate(answer_field(data, "dil_hand_edits", scorer=scorer)):
            check(f"dil_hand_edits.{i}.tie", entry["tie"], tm | sources | {"brief", None})
            if (entry["effect"] in ("neither", "unreadable")) != (entry["tie"] is None):
                errors.append(dict(field=f"dil_hand_edits.{i}.tie", error="hand_edit_tie_mismatch"))
    return errors


def _act_refs(value, field=""):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _act_refs(child, key)
    elif isinstance(value, list):
        for child in value:
            yield from _act_refs(child, field)
    elif isinstance(value, str) and cited_ids(value, field):
        yield field, value


def validate_v6(dim, data, facts, context, ids=None, *, prompt=None, scorer):
    require_scorer(scorer)
    if prompt is None:
        from aiw_scoring.step_library_v6 import active_library

        validate = validator(dim, active_library(facts))
    else:
        validate = prompt["validate"]
    try:
        validate(data)
    except fastjsonschema.JsonSchemaValueException as exc:
        return data, [dict(field=".".join(exc.path[1:]) or "$", error=f"schema:{exc.rule}")]
    for key in ("act_positions", "act_kinds", "failed_turns", "case", "code_facts"):
        if context is None or key not in context:
            return data, [dict(field="$", error=f"missing_{key}")]
    allowed = set(context.get("packet_ids", context["act_positions"]) if ids is None else ids)
    allowed.update(context.get("missing_final_refs", []))
    allowed.update(context.get("missing_refs", []))
    errors = []
    for field, ref in _act_refs(data):
        if dim == "discernment" and field == "closed_by" and ref == "unknown":
            continue
        if ref not in allowed:
            errors.append(dict(field=field, error="unknown_packet_id"))
        elif field != "ref" and not re.fullmatch(r"[MARFDS]\d*", ref):
            if not (field in ("after", "failed_turn") and re.fullmatch(r"X\d+", ref)):
                errors.append(dict(field=field, error="invalid_act_id"))
    for i, entry in enumerate(data["cannot_assess_items"]):
        if entry["reason"] == "absent_record" and not entry["ref"].startswith("MISSING:"):
            errors.append(dict(field=f"cannot_assess_items.{i}.ref", error="invalid_missing_ref"))
        if entry["reason"] == "ai_turn_failed" and not re.fullmatch(r"X\d+", entry["ref"]):
            errors.append(dict(field=f"cannot_assess_items.{i}.ref", error="invalid_failure_ref"))
    original = data
    if prompt is not None and "schema" in prompt and scorer == "draft_11":
        data = schema_answer(data)
    errors.extend(membership_errors(dim, data, facts, scorer=scorer))
    errors.extend(actor_errors(dim, data, context, scorer=scorer))
    positions = context["act_positions"]
    positional = {
        "delegation": ("del_asks_approach",),
        "diligence": (
            "dil_named_checks",
            "dil_source_comparisons",
            "dil_general_checks",
            "dil_unshared_removals",
        ),
    }
    for field in positional.get(dim, ()):
        if field == "dil_unshared_removals" and not trigger_on("must_not_share", facts):
            continue
        for i, entry in enumerate(answer_field(data, field, scorer=scorer)):
            if entry["act"] not in positions:
                errors.append(dict(field=f"{field}.{i}.act", error="missing_act_position"))
    if dim == "description":
        writes = data["des_writes"]
        if (writes["answer"] == "yes") != bool(writes["acts"]):
            errors.append(dict(field="des_writes", error="instruction_answer_mismatch"))
        if context["case"] == 1 and data["des_requests"]:
            errors.append(dict(field="des_requests", error="ai_turn_failed_description_requests"))
    elif dim == "delegation":
        fails = {e["act"] for e in answer_field(data, "del_ai_step_fails", scorer=scorer)}
        if any(not act.startswith("A") for act in fails):
            errors.append(dict(field="del_ai_step_fails", error="failure_not_ai_message"))
        for i, entry in enumerate(answer_field(data, "del_reassigns", scorer=scorer)):
            after, act = entry["after"], entry["act"]
            if after not in fails | set(context["failed_turns"]):
                errors.append(dict(field=f"del_reassigns.{i}.after", error="unknown_ai_failure"))
            elif (
                after not in positions or act not in positions or positions[after] >= positions[act]
            ):
                errors.append(dict(field=f"del_reassigns.{i}.act", error="reassign_before_failure"))
    elif dim == "discernment":
        errors.extend(issue_errors(data, context))
    elif dim == "diligence":
        errors.extend(basis_errors(data, facts, allowed, scorer=scorer))
        if not is_removed("dil_8", scorer=scorer):
            expected = {
                act for acts in context["code_facts"]["edits_after_ai"].values() for act in acts
            }
            actual = [e["act"] for e in answer_field(data, "dil_hand_edits", scorer=scorer)]
            missing = context["code_facts"].get("missing_edit_bodies", {})
            for i, entry in enumerate(answer_field(data, "dil_hand_edits", scorer=scorer)):
                if (entry["effect"] == "unreadable") != (entry["act"] in missing):
                    errors.append(
                        dict(
                            field=f"dil_hand_edits.{i}.effect",
                            error="hand_edit_readability_mismatch",
                        )
                    )
            if (
                not context["code_facts"].get("diligence_unknown_reasons")
                and set(actual) != expected
            ) or len(actual) != len(set(actual)):
                errors.append(dict(field="dil_hand_edits", error="hand_edits_incomplete"))
    if not errors:
        errors.extend(marker_errors(dim, data, facts, context, scorer=scorer))
    return original, [{k: e[k] for k in ("field", "error")} for e in errors]
