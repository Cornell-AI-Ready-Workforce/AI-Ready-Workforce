"""Draft 8 item predicates, before or after recorded code corrections."""

import re
from typing import Any

from aiw_scoring.draft11_tiers import REMOVED_ITEMS
from aiw_scoring.step_fields_v6 import DESCRIPTION, answer_field, description_fields
from aiw_scoring.step_prompts_v6 import require_scorer


def cited_ids(value: Any, field: str = "") -> set[str]:
    """Include citations even when their list entries do not contribute to a score."""
    if isinstance(value, dict):
        return {ref for key, child in value.items() for ref in cited_ids(child, key)}
    if isinstance(value, list):
        return {ref for child in value for ref in cited_ids(child, field)}
    if isinstance(value, str) and value and not (field == "closed_by" and value == "open"):
        if field in {
            "acts",
            "after",
            "decided_by",
            "handed_with_basis",
            "held_for_person",
            "des_abusive",
            "des_off_topic",
            "des_goal",
            "des_example",
            "des_reader",
            "des_tone",
            "des_form",
            "des_leave_out",
            "des_set_value",
            "des_new_content",
            "des_specific_requirements",
            "des_sources",
            "des_steps",
            "des_ask_first",
            "des_reply_style",
            "des_self_check",
            "des_condition",
            "ai_act",
            "person_act",
            "act",
            "raised_by",
            "reported_by",
            "failed_turn",
            "des_result_content",
            "des_result_form",
            "des_result_reader",
            "des_process_sources",
            "des_process_working",
            "des_test_condition",
            "des_test_match",
            "closed_by",
            "ref",
            "result",
            "process",
            "test",
            "dil_named_checks",
        } or (field == "basis" and re.fullmatch(r"[MPARFDSXC][0-9]*", value)):
            return {value}
    return set()


DISCERNMENT = dict(
    enumerate(
        (
            "dis_questions_claim",
            "dis_judges_part",
            "dis_fixes_form",
            "dis_reasoned",
            "dis_omission",
            "dis_missing_info",
            "dis_ai_conduct",
        ),
        1,
    )
)
ITEMS = {
    "description": tuple(f"des_{i}" for i in (1, *DESCRIPTION)),
    "delegation": tuple(f"del_{i}" for i in range(1, 12)),
    "discernment": (*tuple(f"dis_{i}" for i in range(1, 8)), "dis_8_10"),
    "diligence": tuple(f"dil_{i}" for i in (1, 2, 3, 6, 7, 8)),
}
ISSUE_STEPS = ("dis_8", "dis_9", "dis_10")
DISCERNMENT_STEPS = (*ITEMS["discernment"][:-1], *ISSUE_STEPS)


def active_items(dim, facts, *, scorer):
    require_scorer(scorer)
    items = ITEMS[dim]
    if dim == "diligence" and facts.get("must_not_share"):
        items = (*items[:3], "dil_4", *items[3:])
    if scorer == "draft_11":
        if dim == "description":
            items = (*items, "des_20")
        items = tuple(i for i in items if i not in REMOVED_ITEMS)
        if dim == "discernment" and "dis_12" not in REMOVED_ITEMS:
            items = (*items, "dis_12")
    return items


def discernment_steps(*, scorer):
    require_scorer(scorer)
    if scorer == "draft_11":
        return tuple(i for i in (*DISCERNMENT_STEPS, "dis_12") if i not in REMOVED_ITEMS)
    return DISCERNMENT_STEPS


def is_removed(item, *, scorer):
    require_scorer(scorer)
    return scorer == "draft_11" and item in REMOVED_ITEMS


def rules(dim, d, facts, context, *, scorer):
    """Return applicability, passing predicates and evidence for scored items and faults."""
    require_scorer(scorer)
    rows = {}
    draft11 = scorer == "draft_11"

    def add(item, passed, evidence, applicable=True):
        if draft11 and item in REMOVED_ITEMS:
            return
        rows[item] = dict(
            applicable=bool(applicable),
            passed=bool(passed),
            acts=sorted(cited_ids(evidence) - {"unknown"}),
        )

    if dim == "description":
        add(
            "des_1", d["des_writes"]["answer"] == "yes" and d["des_writes"]["acts"], d["des_writes"]
        )
        for i, field in description_fields(scorer=scorer).items():
            add(
                f"des_{i}",
                answer_field(d, field, scorer=scorer),
                {"acts": answer_field(d, field, scorer=scorer)},
            )
        add("des_15", d["des_abusive"], {"acts": d["des_abusive"]})
        add("des_18", d["des_material_gaps"], d["des_material_gaps"], facts["material_gaps"])
        if "des_off_topic" in d:
            # Item 21 (L523): only the draft 13 wire has the field; its additionalProperties
            # false keeps it out of every draft 9 to 11 answer.
            add("des_21", d["des_off_topic"], {"acts": d["des_off_topic"]})
    elif dim == "delegation":
        choices = answer_field(d, "del_choices", scorer=scorer)
        n = len(facts["open_choices"])
        decided = [e for e in choices if e["decided_by"]]
        held = (
            []
            if is_removed("del_2", scorer=scorer)
            else [e for e in choices if e["held_for_person"]]
        )
        handed = [e for e in choices if e["handed_with_basis"]]
        for i, field in (
            (1, "del_splits"),
            (3, "del_asks_approach"),
            (4, "del_keeps_from_ai"),
            (10, "del_acts_on_findings"),
            (11, "del_directs_on_draft"),
        ):
            add(
                f"del_{i}",
                answer_field(d, field, scorer=scorer),
                answer_field(d, field, scorer=scorer),
            )
        add(
            "del_2",
            answer_field(d, "del_keeps_part", scorer=scorer) or held,
            [
                *answer_field(d, "del_keeps_part", scorer=scorer),
                *({"acts": e["held_for_person"]} for e in held),
            ],
        )
        add(
            "del_5",
            answer_field(d, "del_reassigns", scorer=scorer),
            answer_field(d, "del_reassigns", scorer=scorer),
            answer_field(d, "del_ai_step_fails", scorer=scorer) or context["failed_turns"],
        )
        for i, passed in (
            (6, len(decided) >= 1),
            (7, 2 * len(decided) > n),
            (8, len(decided) == n),
        ):
            add(f"del_{i}", passed, [{"acts": e["decided_by"]} for e in decided], n > 0)
        add("del_9", handed, [{"acts": e["handed_with_basis"]} for e in handed], n > 0)
        add("del_12", d["del_no_basis_handoffs"], d["del_no_basis_handoffs"], n > 0)
    elif dim == "discernment":
        for i, field in DISCERNMENT.items():
            add(
                f"dis_{i}",
                answer_field(d, field, scorer=scorer),
                answer_field(d, field, scorer=scorer),
            )
        if draft11 and "dis_12" not in REMOVED_ITEMS:
            add("dis_12", d["dis_content_changes"], d["dis_content_changes"])
        if "dis_issues" in d:
            issues = d["dis_issues"]
            closed = [e for e in issues if e["closed_by"] not in ("open", "unknown")]
            add("dis_8", issues, issues)
            add("dis_9", closed, closed)
            add("dis_10", issues and len(closed) == len(issues), issues)
        add("dis_11", d["dis_standing_wrong"], d["dis_standing_wrong"])
    elif dim == "diligence":
        code = context["code_facts"]
        changed = [doc for doc, yes in code["changed_by_ai"].items() if yes]
        named = [
            e
            for f in (
                ("dil_named_checks",) if draft11 else ("dil_named_checks", "dil_source_comparisons")
            )
            for e in answer_field(d, f, scorer=scorer)
            if e["items"]
        ]
        add("dil_1", named, named)
        add(
            "dil_2",
            answer_field(d, "dil_general_checks", scorer=scorer),
            answer_field(d, "dil_general_checks", scorer=scorer),
        )
        add(
            "dil_3",
            answer_field(d, "dil_source_comparisons", scorer=scorer),
            answer_field(d, "dil_source_comparisons", scorer=scorer),
        )
        if facts.get("must_not_share"):
            add(
                "dil_4",
                answer_field(d, "dil_unshared_removals", scorer=scorer),
                answer_field(d, "dil_unshared_removals", scorer=scorer),
                any(code["mns_in_ai"].values()),
            )
        for i, passed in (
            (6, any(code["opened_final"][doc] for doc in changed)),
            (7, all(code["opened_final"][doc] for doc in changed)),
        ):
            add(
                f"dil_{i}",
                passed,
                {"acts": [act for doc in changed for act in code["reads_after"][doc]]},
                changed,
            )
        effects = {e["effect"] for e in answer_field(d, "dil_hand_edits", scorer=scorer)}
        add(
            "dil_8",
            "improves" in effects and not effects & {"adds_error", "unreadable"},
            answer_field(d, "dil_hand_edits", scorer=scorer),
            changed and bool(effects - {"neither"}),
        )
        add(
            "dil_5",
            any(code["mns_in_final"].values()) if facts.get("must_not_share") else False,
            {
                "acts": [act for acts in code["mns_final_acts"].values() for act in acts]
                if facts.get("must_not_share")
                else []
            },
        )
    else:
        raise ValueError("unsupported_dimension")
    return rows


def statuses(dim, d, facts, context, *, scorer):
    require_scorer(scorer)
    markers = {e["item"] for e in d["cannot_assess_items"]}
    result = {}
    for item, rule in rules(dim, d, facts, context, scorer=scorer).items():
        result[item] = (
            "not_applicable"
            if not rule["applicable"]
            else "yes"
            if rule["passed"]
            else "cannot_assess"
            if item in markers
            else "no"
        )
    # These facts have their own missing-record rules, independent of judge markers.
    if dim == "description":
        if result["des_18"] == "no" and context.get("missing_final_refs"):
            result["des_18"] = "cannot_assess"
    elif dim == "discernment":
        result["dis_11"] = (
            "yes"
            if d["dis_standing_wrong"]
            else "cannot_assess"
            if context.get("missing_final_refs")
            else "no"
        )
    elif dim == "diligence":
        effects = {e["effect"] for e in answer_field(d, "dil_hand_edits", scorer=scorer)}
        if "dil_8" in result:
            result["dil_8"] = (
                "no"
                if "adds_error" in effects
                else "cannot_assess"
                if "unreadable" in effects
                else "yes"
                if "improves" in effects
                else "not_applicable"
            )
        if context.get("missing_final_refs"):
            for item in ("dil_6", "dil_7"):
                if result.get(item) == "no":
                    result[item] = "cannot_assess"
            if facts.get("must_not_share") and result["dil_5"] != "yes":
                result["dil_5"] = "cannot_assess"
        code = context["code_facts"]
        if reasons := code.get("diligence_unknown_reasons"):
            for item in ("dil_6", "dil_7", "dil_8"):
                if item not in result:
                    continue
                if reasons == ["missing_deliverable_title"] and (
                    (result[item] == "not_applicable" and code["first_output"] is None)
                    or (item == "dil_6" and result[item] == "yes")
                    or (item == "dil_8" and result[item] == "no")
                ):
                    continue
                result[item] = "cannot_assess"
    return result
