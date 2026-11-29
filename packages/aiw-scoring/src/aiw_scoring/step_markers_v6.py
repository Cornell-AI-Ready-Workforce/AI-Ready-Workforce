"""Per-item G1, G2, G4 and G5 checks and correction receipts for draft 8."""

from copy import deepcopy

from aiw_scoring.step_items_v6 import discernment_steps, rules
from aiw_scoring.step_prompts_v6 import require_scorer


class MarkerCorrectionError(RuntimeError):
    """A code correction cannot produce a valid marker set; never treat it as judge error."""

    def __init__(self, dim, context, check):
        self.check = check
        super().__init__(
            f"marker_reconciliation_failed: session={context.get('session_id', 'unknown')} "
            f"dimension={dim} check={check}"
        )


def required_markers(dim, d, facts, context, *, scorer):
    require_scorer(scorer)
    raw = rules(dim, d, facts, context, scorer=scorer)
    failed, case = context["failed_turns"], context["case"]
    required = {}
    ordered = sorted(failed, key=context["act_positions"].__getitem__)
    if case == 1:
        eligible = {
            "description": (),
            "delegation": ("del_10", "del_11"),
            "discernment": discernment_steps(scorer=scorer),
            "diligence": ("dil_1", "dil_2"),
        }[dim]
        required.update(
            {
                item: ("ai_turn_failed", ordered[0])
                for item in eligible
                if item in raw and not raw[item]["passed"]
            }
        )
    elif case == 2 and dim == "discernment" and "dis_issues" in d:
        unknown = [e for e in d["dis_issues"] if e["closed_by"] == "unknown"]
        if unknown:
            ref = min((e["failed_turn"] for e in unknown), key=context["act_positions"].__getitem__)
            if not raw["dis_9"]["passed"]:
                required["dis_9"] = ("ai_turn_failed", ref)
            if not any(e["closed_by"] == "open" for e in d["dis_issues"]):
                required["dis_10"] = ("ai_turn_failed", ref)
    if dim == "discernment" and context.get("missing_final_refs") and not d["dis_standing_wrong"]:
        required["dis_11"] = ("absent_record", context["missing_final_refs"][0])
    return required


def marker_errors(dim, d, facts, context, *, code_set=False, scorer):
    require_scorer(scorer)
    raw = rules(dim, d, facts, context, scorer=scorer)
    required = required_markers(dim, d, facts, context, scorer=scorer)
    entries = d["cannot_assess_items"]
    errors = []
    if len({e["item"] for e in entries}) != len(entries):
        errors.append(dict(field="cannot_assess_items", error="duplicate_item_marker"))
    for i, entry in enumerate(entries):
        item, reason, ref = (entry[k] for k in ("item", "reason", "ref"))
        code = None
        if item not in raw:
            code = "marker_not_used"
        elif reason == "ai_turn_failed" and context["case"] == 2 and not code_set:
            code = "ai_turn_failed_not_allowed"
        elif raw[item]["passed"] and raw[item]["applicable"]:
            code = "marker_on_passing_item"
        elif (
            reason == "absent_record"
            and item not in ("des_15", "des_21", "del_12")
            and (
                not raw[item]["applicable"]
                or item == "dil_8"
                or (item == "dis_11" and item not in required)
            )
        ):
            code = "marker_not_used"
        elif reason == "ai_turn_failed":
            case = context["case"]
            allowed = (
                {
                    "description": (),
                    "delegation": ("del_10", "del_11"),
                    "discernment": discernment_steps(scorer=scorer),
                    "diligence": ("dil_1", "dil_2"),
                }[dim]
                if case == 1
                else ("dis_9", "dis_10")
                if case == 2 and dim == "discernment"
                else ()
            )
            if item not in allowed:
                code = "ai_turn_failed_not_allowed"
            elif ref not in context["failed_turns"]:
                code = "ai_turn_failed_unknown_ref"
            elif item not in required:
                code = "ai_turn_failed_open_item"
            elif required[item][1] != ref:
                code = "ai_turn_failed_first_ref" if case == 1 else "ai_turn_failed_earliest_ref"
        if code:
            errors.append(
                dict(
                    field=f"cannot_assess_items.{i}",
                    error=code,
                    marker=deepcopy(entry),
                    action="removed",
                )
            )
    for item, (reason, ref) in required.items():
        if context["case"] == 2 and reason == "ai_turn_failed" and not code_set:
            continue
        found = next((e for e in entries if e["item"] == item), None)
        valid_ref = found is not None and (
            found["ref"] in context.get("missing_final_refs", [])
            if item == "dis_11"
            else found["ref"] == ref
        )
        if found is None or found["reason"] != reason or not valid_ref:
            errors.append(
                dict(
                    field="cannot_assess_items",
                    error="missing_final_required"
                    if reason == "absent_record"
                    else "ai_turn_failed_required",
                    action="added",
                    marker=dict(item=item, reason=reason, ref=ref, note=""),
                )
            )
    return errors


def reconcile_markers(dim, original, corrected, facts, context, corrections=None, *, scorer):
    require_scorer(scorer)
    errors = marker_errors(dim, original, facts, context, scorer=scorer)
    if errors:
        raise MarkerCorrectionError(dim, context, errors[0]["error"])
    adjustments, visited = [], set()
    entries = corrected["cannot_assess_items"]
    while errors := marker_errors(dim, corrected, facts, context, code_set=True, scorer=scorer):
        signature = tuple((e["item"], e["reason"], e["ref"]) for e in entries)
        error = errors[0]
        if signature in visited or "action" not in error:
            raise MarkerCorrectionError(dim, context, error["error"])
        visited.add(signature)
        entry, action = error["marker"], error["action"]
        old = None
        if action == "removed":
            entries.remove(entry)
        else:
            old = next((e for e in entries if e["item"] == entry["item"]), None)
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
                causes=deepcopy(corrected.get("dis_issues", corrections or [])),
            )
        )
    return adjustments
