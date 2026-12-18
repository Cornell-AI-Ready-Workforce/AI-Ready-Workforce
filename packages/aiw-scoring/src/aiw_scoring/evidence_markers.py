"""Rubric-driven failure and missing-record marker reconciliation."""

from copy import deepcopy
from functools import lru_cache

from aiw_scoring.candidates_final import SIX_ITEMS
from aiw_scoring.evidence_primitives import item_rows, predicates
from aiw_scoring.library_runtime import runtime
from aiw_scoring.library_selection import library_choice
from aiw_scoring.rubric import read_json
from aiw_scoring.rubric_generation import active, generation_plan


class EvidenceMarkerError(RuntimeError):
    def __init__(self, dim, context, check):
        self.check = check
        super().__init__(
            f"marker_reconciliation_failed: session={context.get('session_id', 'unknown')} "
            f"dimension={dim} check={check}"
        )


def marker_field(spec):
    return next(
        name
        for name, source in spec.specification["sources"].items()
        if source["wire"] == "markers"
    )


def discernment_markers(spec, dim, data, context):
    """Return whether to score the full base, and the fields for scoring."""
    if (
        dim != "discernment"
        or not context
        or library_choice(spec) is None
        or dim not in runtime(spec).snapshot.get("fixed_dimensions", ())
    ):
        return False, data
    # In case 1 the fixed row converter supplies markers for every unpassed
    # legacy step. Validate them before projecting the six selected items.
    if context.get("case") == 1:
        return True, data
    # Other cases keep the selected issue history. Excluded steps must not
    # enter the hand-edit reducer's check for all selected items being unknown.
    markers = data.get("cannot_assess_items")
    if (not context.get("missing_refs") or not isinstance(markers, list)
            or set(spec.inventory()["scored"][dim]) != SIX_ITEMS):
        return False, data
    kept = [
        row for row in markers
        if not (
            isinstance(row, dict)
            and row.get("item") in ("dis_8", "dis_9", "dis_10")
            and row.get("reason") == "absent_record"
            and row.get("ref") in context["missing_refs"]
        )
    ]
    if len(kept) != len(markers):
        return False, dict(data, cannot_assess_items=kept)
    return False, data


@lru_cache(maxsize=16)
def _base_marker_order(raw, field):
    schema = read_json(raw)
    return tuple(schema["properties"][field]["items"]["properties"]["item"]["enum"])


def _marker_order(spec, dim, facts):
    # The frozen wire enum orders marker checks independently of item scoring.
    # Conditional insertion uses the same authenticated assembly recipe.
    plan = generation_plan(spec)
    dimension = next(row for row in plan["dimensions"] if row["dimension"] == dim)
    order = list(_base_marker_order(spec.templates[dimension["wire"]], marker_field(spec)))
    for section in plan["schema_sections"]:
        if section["dimension"] == dim and active(section["when"], facts):
            order.insert(order.index(section["unknown_after"]) + 1, section["unknown_item"])
    return {item: index for index, item in enumerate(order)}


def row_policies(spec, dim, facts):
    result = {}
    rows = [
        *item_rows(spec, dim, facts),
        *(row for row in spec.specification["gates"] if row["dimension"] == dim),
    ]
    for row in rows:
        ids = [step["id"] for step in row.get("reduce", {}).get("steps", ())] or [row["id"]]
        for item in ids:
            result[item] = (row, spec.policies["unknown_policies"][row["unknown_policy"]])
    order = _marker_order(spec, dim, facts)
    return dict(sorted(result.items(), key=lambda entry: order.get(entry[0], len(order))))


def failed_turn_steps(spec, policies, raw):
    """Separate requested labels from base steps used only by another step."""
    choice = library_choice(spec)
    requested, hidden = [], set()
    for item, (_, policy) in policies.items():
        if policy["case_one"] != "first_failed_turn_if_not_passed" or raw[item]["passed"]:
            continue
        if (choice is not None and item not in choice["items"]
                and item in runtime(spec).snapshot["items"]):
            hidden.add(item)
        else:
            requested.append(item)
    return requested, hidden


def required_markers(spec, dim, data, facts, context):
    raw = predicates(spec, dim, data, facts, context)
    policies = row_policies(spec, dim, facts)
    required = {}
    case, failures = context["case"], context["failed_turns"]
    if case == 1:
        ordered = sorted(failures, key=context["act_positions"].__getitem__)
        requested, _ = failed_turn_steps(spec, policies, raw)
        required.update({item: ("ai_turn_failed", ordered[0]) for item in requested})
    elif case == 2:
        for row in item_rows(spec, dim, facts):
            policy = spec.policies["unknown_policies"][row["unknown_policy"]]
            if policy["case_two"] != "issue_unknown_steps":
                continue
            issues = data[row["source"]]
            unknown = [entry for entry in issues if entry["closed_by"] == "unknown"]
            if not unknown:
                continue
            ref = min(
                (entry["failed_turn"] for entry in unknown),
                key=context["act_positions"].__getitem__,
            )
            for step in row["reduce"]["steps"]:
                if (step["predicate"] == "any_closed" and not raw[step["id"]]["passed"]) or (
                    step["predicate"] == "all_closed_nonempty"
                    and not any(entry["closed_by"] == "open" for entry in issues)
                ):
                    required[step["id"]] = ("ai_turn_failed", ref)
    for item, (_, policy) in policies.items():
        if (
            policy["absent_marker"] == "required_missing_final"
            and context.get("missing_final_refs")
            and not raw[item]["passed"]
        ):
            required[item] = ("absent_record", context["missing_final_refs"][0])
    return required


def marker_errors(spec, dim, data, facts, context, *, code_set=False):
    raw = predicates(spec, dim, data, facts, context)
    required = required_markers(spec, dim, data, facts, context)
    policies = row_policies(spec, dim, facts)
    field = marker_field(spec)
    entries, errors = data[field], []
    if len({entry["item"] for entry in entries}) != len(entries):
        errors.append(dict(field=field, error="duplicate_item_marker"))
    for index, entry in enumerate(entries):
        item, reason, ref = (entry[key] for key in ("item", "reason", "ref"))
        code = None
        policy = policies[item][1] if item in policies else None
        if item not in raw:
            code = "marker_not_used"
        elif reason == "ai_turn_failed" and context["case"] == 2 and not code_set:
            code = "ai_turn_failed_not_allowed"
        elif raw[item]["passed"] and raw[item]["applicable"]:
            code = "marker_on_passing_item"
        elif (
            reason == "absent_record"
            and policy["absent_marker"] != "fault_exception"
            and (
                not raw[item]["applicable"]
                or policy["absent_marker"] == "unreadable_effect"
                or (policy["absent_marker"] == "required_missing_final" and item not in required)
            )
        ):
            code = "marker_not_used"
        elif reason == "ai_turn_failed":
            allowed = (
                policy["case_one"] == "first_failed_turn_if_not_passed"
                if context["case"] == 1
                else policy["case_two"] == "issue_unknown_steps"
                and any(
                    step["id"] == item
                    and step["predicate"] in ("any_closed", "all_closed_nonempty")
                    for step in policies[item][0].get("reduce", {}).get("steps", ())
                )
                if context["case"] == 2
                else False
            )
            if not allowed:
                code = "ai_turn_failed_not_allowed"
            elif ref not in context["failed_turns"]:
                code = "ai_turn_failed_unknown_ref"
            elif item not in required:
                code = "ai_turn_failed_open_item"
            elif required[item][1] != ref:
                code = (
                    "ai_turn_failed_first_ref"
                    if context["case"] == 1
                    else "ai_turn_failed_earliest_ref"
                )
        if code:
            errors.append(
                dict(field=f"{field}.{index}", error=code, marker=deepcopy(entry), action="removed")
            )
    for item, (reason, ref) in required.items():
        if context["case"] == 2 and reason == "ai_turn_failed" and not code_set:
            continue
        found = next((entry for entry in entries if entry["item"] == item), None)
        policy = policies[item][1]
        valid_ref = found is not None and (
            found["ref"] in context.get("missing_final_refs", [])
            if policy["absent_marker"] == "required_missing_final"
            else found["ref"] == ref
        )
        if found is None or found["reason"] != reason or not valid_ref:
            errors.append(
                dict(
                    field=field,
                    error="missing_final_required"
                    if reason == "absent_record"
                    else "ai_turn_failed_required",
                    action="added",
                    marker=dict(item=item, reason=reason, ref=ref, note=""),
                )
            )
    return errors


def reconcile_markers(spec, dim, original, corrected, facts, context, corrections):
    errors = marker_errors(spec, dim, original, facts, context)
    if errors:
        raise EvidenceMarkerError(dim, context, errors[0]["error"])
    adjustments, visited = [], set()
    entries = corrected[marker_field(spec)]
    issue_source = next(
        (
            name
            for name, source in spec.specification["sources"].items()
            if source["kind"] == "issue_chain" and source["dimension"] == dim
        ),
        None,
    )
    while errors := marker_errors(spec, dim, corrected, facts, context, code_set=True):
        signature = tuple((entry["item"], entry["reason"], entry["ref"]) for entry in entries)
        error = errors[0]
        if signature in visited or "action" not in error:
            raise EvidenceMarkerError(dim, context, error["error"])
        visited.add(signature)
        entry, action = error["marker"], error["action"]
        old = None
        if action == "removed":
            entries.remove(entry)
        else:
            old = next((value for value in entries if value["item"] == entry["item"]), None)
            if old is not None:
                entries.remove(old)
                action = "replaced"
            entries.append(entry)
        adjustments.append(
            dict(
                dimension=dim,
                item=entry["item"],
                marker=deepcopy(entry),
                action=action,
                check=error["error"],
                **({"old_marker": old} if old else {}),
                causes=deepcopy(corrected[issue_source] if issue_source else corrections),
            )
        )
    return adjustments
