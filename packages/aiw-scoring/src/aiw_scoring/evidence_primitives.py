"""Closed evidence primitives, with parameters supplied by the compiled rubric."""

import re
from copy import deepcopy

from aiw_scoring.library_selection import item_triggers
from aiw_scoring.rubric_generation import trigger_on


def active(row, facts):
    return trigger_on(row.get("activation", "always"), facts)


def all_citations(value):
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
    }

    def visit(node, key=""):
        if isinstance(node, dict):
            return {ref for name, child in node.items() for ref in visit(child, name)}
        if isinstance(node, (list, tuple)):
            return {ref for child in node for ref in visit(child, key)}
        if isinstance(node, str) and node and node != "unknown":
            if key == "closed_by" and node == "open":
                return set()
            if key in keys or (key == "basis" and re.fullmatch(r"[MPARFDSXC][0-9]*", node)):
                return {node}
        return set()

    return sorted(visit(value))


def source_value(spec, source, data, facts, context):
    """Read judge evidence or the selected code fact, without legacy item names."""
    definition = spec.specification["sources"][source]
    if definition["origin"] == "judge":
        return deepcopy(data[source])
    code = context["code_facts"]
    rule = definition["code_rule"]
    if rule == "final_file_access":
        changed = [doc for doc, yes in code["changed_by_ai"].items() if yes]
        return dict(
            values=[code["opened_final"][doc] for doc in changed],
            acts=[act for doc in changed for act in code["reads_after"][doc]],
        )
    if rule == "final_protected_presence":
        enabled = trigger_on("must_not_share", facts)
        return dict(
            values=list(code.get("mns_in_final", {}).values()) if enabled else [],
            acts=[act for acts in code.get("mns_final_acts", {}).values() for act in acts]
            if enabled
            else [],
        )
    return {}


def act_list(value, reduce):
    return (
        value["answer"] == "yes" and bool(value["acts"]) if reduce == "instruction" else bool(value)
    )


def fact_rows(value, reduce):
    if reduce not in ("any_decided", "any_handed"):
        return bool(value), value
    key = "decided_by" if reduce == "any_decided" else "handed_with_basis"
    selected = [entry for entry in value if entry[key]]
    return bool(selected), [{"acts": entry[key]} for entry in selected]


def ordered_relation(value):
    return bool(value)


def issue_chain(value, predicate):
    closed = [entry for entry in value if entry["closed_by"] not in ("open", "unknown")]
    outcomes = {
        "any_raised": bool(value),
        "any_closed": bool(closed),
        "all_closed_nonempty": bool(value) and len(value) == len(closed),
    }
    return outcomes[predicate], closed if predicate == "any_closed" else value


def named_check(value):
    selected = [entry for entry in value if entry.get("items")]
    return bool(selected), selected


def file_open(value, reduce):
    values = value.get("values", [])
    return any(values) if reduce == "any_opened" else all(values)


def hand_edit(value):
    effects = {entry["effect"] for entry in value}
    return "improves" in effects and not effects & {"adds_error", "unreadable"}


def protected_content(value):
    return any(value.get("values", ())) if isinstance(value, dict) else bool(value)


def graded_steps(row, statuses):
    steps = {step["id"]: statuses[step["id"]] for step in row["reduce"]["steps"]}
    return dict(
        kind="graded",
        points_possible=row["reduce"]["points_possible"],
        points_earned=sum(value == "yes" for value in steps.values())
        * row["reduce"]["points_per_step"],
        points_unknown=sum(value == "cannot_assess" for value in steps.values())
        * row["reduce"]["points_per_step"],
        steps=steps,
    )


def applicable(row, value, source, data, facts, context, spec):
    rule = row.get("applicability", "always")
    code = context["code_facts"]
    if rule == "always":
        return True
    if rule in ("open_choices", "material_gaps"):
        return bool(facts[rule])
    if rule == "ai_failure":
        return bool(
            context["failed_turns"]
            or any(
                data.get(name)
                for name in spec.specification["sources"][source].get("depends_on", ())
            )
        )
    if rule == "protected_in_ai":
        return any(code.get("mns_in_ai", {}).values())
    if rule == "changed_files":
        return any(code["changed_by_ai"].values())
    return any(code["changed_by_ai"].values()) and bool(
        {entry["effect"] for entry in value} - {"neither"}
    )


def item_rows(spec, dim, facts):
    triggers = item_triggers(spec)
    return [row for row in spec.specification["items"]
            if row["dimension"] == dim and active(row, facts)
            and trigger_on(triggers.get(row["id"], "always"), facts)]


def predicates(spec, dim, data, facts, context):
    items = item_rows(spec, dim, facts)
    # Relation predicates precede aggregate and reassignment predicates in the
    # legacy join protocol. This affects serialized status-map order only.
    items = [
        row
        for pairs in (True, False)
        for row in items
        if (spec.specification["sources"][row["source"]]["wire"] == "pairs") is pairs
    ]
    rows = [
        *items,
        *(row for row in spec.specification["gates"] if row["dimension"] == dim),
    ]
    result = {}
    for row in rows:
        source = row["source"]
        definition = spec.specification["sources"][source]
        value = source_value(spec, source, data, facts, context)
        kind = row.get("reduce", {}).get("kind", row.get("predicate"))
        if kind == "graded_steps":
            for step in row["reduce"]["steps"]:
                passed, selected = issue_chain(value, step["predicate"])
                result[step["id"]] = dict(
                    applicable=True, passed=passed, acts=all_citations(selected)
                )
            continue
        selected = value
        if kind in ("any_decided", "any_handed"):
            passed, selected = fact_rows(value, kind)
        elif kind == "named_nonempty":
            passed, selected = named_check(value)
        elif kind in ("any_opened", "all_opened"):
            passed = file_open(value, kind)
        elif kind == "edit_precedence":
            passed = hand_edit(value)
        elif kind == "any" or definition["kind"] == "protected_content":
            passed = protected_content(value)
        elif definition["kind"] == "ordered_relation":
            passed = ordered_relation(value)
        elif definition["kind"] == "fact_rows":
            passed, selected = fact_rows(value, kind)
        else:
            passed = act_list(value, kind)
        acts = all_citations(selected)
        if definition["wire"] == "act_ids":
            acts = sorted({act for act in selected if act and act != "unknown"})
        result[row["id"]] = dict(
            applicable=bool(applicable(row, value, source, data, facts, context, spec)),
            passed=bool(passed),
            acts=acts,
        )
    return result
