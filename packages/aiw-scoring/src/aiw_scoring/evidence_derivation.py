"""Derive-only item reducers and score-neutral annotations over base evidence."""

import re

from aiw_scoring.candidates_final import HAND_ITEM, uses_hand_edits
from aiw_scoring.evidence_primitives import all_citations, graded_steps, named_check
from aiw_scoring.library_triggers import trigger_on
from aiw_scoring.rubric_candidates import is_draft16
from aiw_scoring.rubric_selection import item_ids


def classify_gaps(rule, facts):
    result = {}
    for gap in facts[rule["facts_field"]]:
        kinds = [
            kind
            for suffix, kind in rule["suffixes"].items()
            if isinstance(gap, str) and gap.endswith(suffix)
        ]
        if len(kinds) != 1:
            raise ValueError("unknown_gap_kind")
        result[gap] = kinds[0]
    return result


def validate_derivation_facts(spec, facts):
    for rule in spec.specification.get("derivation", {}).get("gap_flags", ()):
        classify_gaps(rule, facts)


def _item(rule, evidence, data, facts, context, *, hand_edits=None, request_email=False):
    status = evidence["item_statuses"][rule["unknown_from"]]
    value = (data if rule["view"] == "raw" else evidence["joined_answer"])[rule["source"]]
    if rule["reduce"] == "hand_fix":
        wrong = {row[rule["key"]] for row in data[rule["exclude_source"]]}
        selected = (hand_edits if hand_edits is not None else
                    [row for row in value if row[rule["key"]] not in wrong])
        scored = [
            s for item, s in evidence["item_statuses"].items() if item != rule["unknown_from"]
        ]
        if not scored:
            raise ValueError("draft12_discernment_statuses_missing")
        # A chat reply can support other Discernment steps. Only an AI file
        # revision gives the person an opportunity to edit that file by hand.
        no_ai_file = hand_edits is not None and context["code_facts"]["first_output"] is None
        result = (
            "cannot_assess"
            if no_ai_file or status == "cannot_assess"
            else "yes"
            if selected
            else "cannot_assess"
            if all(s == "cannot_assess" for s in scored)
            else "no"
        )
        acts = sorted({row["act"] for row in selected})
    else:
        if status not in ("yes", "no", "cannot_assess"):
            raise ValueError("draft13_named_check_status_invalid")
        bases = {row["id"] for row in facts[rule["facts_field"]]}
        bases.update(
            ref
            for ref in context["packet_ids"]
            if re.fullmatch(re.escape(rule["packet_prefix"]) + r"\d+", ref)
        )
        # request_email is a wire literal even when the facts use a different source id.
        if request_email:
            bases.add("request_email")
        bases -= set(rule["exclude"])
        _, selected = named_check(value)
        selected = [row for row in selected if row["basis"] in bases]
        result = "cannot_assess" if status == "cannot_assess" else "yes" if selected else "no"
        acts = all_citations(selected)
    return dict(id=rule["id"], status=result, acts=acts if result == "yes" else [])


def derive_overlay(spec, dimension, evidence, data, facts, context):
    rules = spec.specification["derivation"]
    validate_derivation_facts(spec, facts)
    hand_edits = None
    if uses_hand_edits(rules.get('candidates_contract', {}).get('builder'), dimension):
        if 'dis_hand_edits' not in data:
            raise ValueError(f'hand_edits_missing: cannot recompute {HAND_ITEM}')
        hand_edits = data['dis_hand_edits']
    # New items read the base status map before any output gate is removed.
    added = []
    for rule in rules["items"]:
        if "judge" in rule:
            continue
        if rule["dimension"] != dimension:
            continue
        added.append(_item(rule, evidence, data, facts, context, hand_edits=hand_edits,
                           request_email=rule["id"] == "dil_9" and is_draft16(rules)))
        if rule["copy_markers"]:
            evidence["cannot_assess"].extend(
                dict(marker, item=rule["id"])
                for marker in list(evidence["cannot_assess"])
                if marker["item"] == rule["unknown_from"]
            )
    for name in rules["remove_gates"]:
        for field in ("faults", "gates", "item_statuses"):
            evidence[field].pop(name, None)
        evidence["cannot_assess"] = [
            row for row in evidence["cannot_assess"] if row["item"] != name
        ]
    evidence["items"].extend(added)
    evidence["item_statuses"].update({row["id"]: row["status"] for row in added})
    annotations = {}
    for rule in rules["gap_flags"]:
        if rule["dimension"] != dimension:
            continue
        kinds = classify_gaps(rule, facts)
        gaps = {row["id"] for row in data[rule["source"]]}
        if not gaps <= kinds.keys():
            raise ValueError("unknown_material_gap")
        for kind in rule["suffixes"].values():
            annotations[kind] = (
                "cannot_assess"
                if evidence["faults"][rule["fault"]] == "cannot_assess"
                else any(kinds[gap] == kind for gap in gaps)
            )
    for rule in rules["code_flags"]:
        if rule["dimension"] != dimension:
            continue
        try:
            values = context["code_facts"][rule["source"]]
        except KeyError, TypeError:
            raise ValueError("draft13_code_facts_missing") from None
        if not isinstance(values, dict) or any(type(v) is not bool for v in values.values()):
            raise ValueError("draft13_code_facts_invalid")
        annotations[rule["field"]] = not any(values.values())
    for rule in rules.get("code_faults", ()):
        # L521: not applicable, and absent from the output, when the facts list nothing.
        if (rule["dimension"] != dimension
                or not trigger_on("nonempty:" + rule["facts_field"], facts)):
            continue
        try:
            found = context[rule["source"]]
        except KeyError, TypeError:
            raise ValueError("draft13_chat_acts_missing") from None
        if (
            not isinstance(found, dict)
            or set(found) != {row["id"] for row in facts[rule["facts_field"]]}
            or any(
                not isinstance(acts, list) or any(not isinstance(act, str) for act in acts)
                for acts in found.values()
            )
        ):
            raise ValueError("draft13_chat_acts_invalid")
        acts = sorted({act for values in found.values() for act in values})
        status = "yes" if acts else "no"
        evidence["faults"][rule["id"]] = bool(acts)
        evidence["gates"][rule["id"]] = dict(status=status, acts=acts)
        evidence["item_statuses"][rule["id"]] = status
    excluded = set(rules.get("exclude_items", ()))
    if excluded:
        definitions = {row["id"]: row for row in spec.specification["items"]}
        kept = item_ids(spec.specification["items"])
        excluded |= item_ids(spec.base.specification["items"]) - kept
        evidence["items"] = [row for row in evidence["items"] if row["id"] in definitions]
        for row in evidence["items"]:
            if row.get("kind") == "graded":
                row.update(graded_steps(definitions[row["id"]], evidence["item_statuses"]))
        for key in excluded:
            evidence["item_statuses"].pop(key, None)
        evidence["cannot_assess"] = [
            row for row in evidence["cannot_assess"] if row["item"] not in excluded
        ]
    evidence.update(annotations=annotations)
    return evidence


def scoring_faults(spec, cell):
    faults = dict(cell["faults"])
    for rule in spec.specification.get("derivation", {}).get("gap_flags", ()):
        if rule["fault"] in faults:
            faults[rule["fault"]] = cell[rule["blocking"]]
    return faults
