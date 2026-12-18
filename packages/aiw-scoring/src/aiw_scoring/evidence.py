"""Rubric-driven evidence derivation; scoring.derive_score calls derive_evidence.

This boundary produces corrected evidence, item statuses, gates, records and
markers. Tier weights and level calculation remain the later scoring step.
"""

from copy import deepcopy

from aiw_scoring.evidence_corrections import correct_evidence
from aiw_scoring.evidence_markers import (
    EvidenceMarkerError,
    discernment_markers,
    failed_turn_steps,
    marker_errors,
    marker_field,
    reconcile_markers,
    row_policies,
)
from aiw_scoring.evidence_primitives import graded_steps, item_rows, predicates
from aiw_scoring.library_selection import base_for, overlay_for


def statuses(spec, dimension, data, facts, context):
    raw = predicates(spec, dimension, data, facts, context)
    policies = row_policies(spec, dimension, facts)
    markers = {entry["item"] for entry in data[marker_field(spec)]}
    hidden = set()
    if context["case"] == 1:
        # The wire omits an unselected prerequisite. Its dependent step still
        # inherits the rubric's unknown status. Leave the judge's evidence intact.
        _, hidden = failed_turn_steps(spec, policies, raw)
    result = {}
    for item, rule in raw.items():
        row, policy = policies[item]
        effects = (
            {entry["effect"] for entry in data[row["source"]]}
            if policy["code_history"] == "edit_error_exception"
            else set()
        )
        status = None
        for outcome in policy["precedence"]:
            if outcome == "not_applicable" and (
                not rule["applicable"]
                or effects
                or policy["code_history"] == "edit_error_exception"
            ):
                status = "not_applicable"
            elif outcome == "yes" and rule["passed"]:
                status = "yes"
            elif outcome == "marker" and (item in markers or item in hidden):
                status = "cannot_assess"
            elif outcome == "no":
                status = "no"
            elif outcome in effects:
                status = {"adds_error": "no", "unreadable": "cannot_assess", "improves": "yes"}[
                    outcome
                ]
            if status is not None:
                break
        status = status or "no"
        missing = policy["missing_final"]
        if context.get("missing_final_refs") and (
            (missing == "when_no" and status == "no")
            or (missing == "unless_passed" and not rule["passed"])
            or (
                missing == "when_active_unless_passed"
                and facts.get("must_not_share")
                and status != "yes"
            )
        ):
            status = "cannot_assess"
        code = context["code_facts"]
        reasons = code.get("diligence_unknown_reasons")
        history = policy["code_history"]
        if reasons and history != "none":
            keep = reasons == ["missing_deliverable_title"] and (
                (status == "not_applicable" and code["first_output"] is None)
                or (row.get("reduce", {}).get("kind") == "any_opened" and status == "yes")
                or (history == "edit_error_exception" and status == "no")
            )
            if not keep:
                status = "cannot_assess"
        result[item] = status
    return result


def derive_evidence(spec, dimension, data, facts, context):
    contract = spec.specification.get('derivation', {}).get('candidates_contract', {})
    if contract.get('builder') == 'discernment_table':
        context = dict(context, discernment_final_state=True)
    if spec.base is not None:
        from aiw_scoring.evidence_derivation import derive_overlay

        full, selected = discernment_markers(spec, dimension, data, context)
        base = spec.base if full else base_for(spec)
        if selected is not data:
            # Direct derivation also rejects invalid markers in the raw answer.
            errors = marker_errors(spec.base, dimension, data, facts, context)
            if errors:
                raise EvidenceMarkerError(dimension, context, errors[0]["error"])
        evidence = derive_evidence(base, dimension, selected, facts, context)
        return derive_overlay(overlay_for(spec, facts), dimension, evidence, data, facts, context)
    corrected, record = correct_evidence(spec, dimension, data, facts, context)
    record["marker_adjustments"] = reconcile_markers(
        spec, dimension, data, corrected, facts, context, record
    )
    status = statuses(spec, dimension, corrected, facts, context)
    raw = predicates(spec, dimension, corrected, facts, context)
    removal = spec.specification["calibration"]["removal"]
    if removal["removed"]:
        status.pop(removal["item"], None)
    items, graded = [], []
    for row in item_rows(spec, dimension, facts):
        if row["kind"] == "graded":
            first = row["reduce"]["steps"][0]["id"]
            graded.append(dict(id=row["id"], **graded_steps(row, status), acts=raw[first]["acts"]))
        elif row["id"] in status:
            item = dict(id=row["id"], status=status[row["id"]], acts=raw[row["id"]]["acts"])
            policy = spec.policies["unknown_policies"][row["unknown_policy"]]
            if (
                policy["code_history"] != "none"
                and item["status"] == "cannot_assess"
                and context["code_facts"].get("diligence_unknown_reasons")
            ):
                item["reason_codes"] = list(context["code_facts"]["diligence_unknown_reasons"])
            items.append(item)
    items.extend(graded)

    def gate(item):
        return "cannot_assess" if status[item] == "cannot_assess" else status[item] == "yes"

    gate_rows = [row for row in spec.specification["gates"] if row["dimension"] == dimension]
    faults = {
        row["id"]: gate(row["id"]) for row in gate_rows if row["effect"]["kind"] == "block_level_5"
    }
    leaks = [gate(row["id"]) for row in gate_rows if row["effect"]["kind"] == "cap_level"]
    floor_id = spec.specification["level_rule"]["floor"]["item"]
    return dict(
        items=items,
        item_statuses=status,
        gates={
            row["id"]: dict(status=status[row["id"]], acts=raw[row["id"]]["acts"])
            for row in gate_rows
        },
        cannot_assess=deepcopy(corrected[marker_field(spec)]),
        joined_answer=corrected,
        record=record,
        floor=gate(floor_id) if floor_id in status else None,
        faults=faults,
        leak=leaks[0] if leaks else False,
    )
