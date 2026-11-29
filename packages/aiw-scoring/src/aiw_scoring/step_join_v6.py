"""Draft 8 code corrections and item-level derivation; raw answers stay intact."""

from copy import deepcopy

from aiw_scoring.step_acts_v6 import person_act
from aiw_scoring.step_evidence_rules import rejected_closers
from aiw_scoring.step_fields_v6 import answer_field, description_fields
from aiw_scoring.step_issues_v6 import correct_issues
from aiw_scoring.step_items_v6 import ISSUE_STEPS, active_items, rules, statuses
from aiw_scoring.step_markers_v6 import reconcile_markers
from aiw_scoring.step_prompts_v6 import require_scorer
from aiw_scoring.step_tiers_v6 import load_tiers
from aiw_scoring.tier_levels import derive_level


def latest_checks(entries, positions):
    """Keep each item's last raise, ordered by the trace rather than the act label."""
    latest = {}
    for entry in entries:
        previous = latest.get(entry["item"])
        if previous is not None and not positions:
            raise ValueError("missing_act_positions")
        if previous is None or positions[entry["raised_by"]] >= positions[previous["raised_by"]]:
            latest[entry["item"]] = entry
    return list(latest.values())


def closed_items(entries, positions):
    return {
        x["item"]
        for x in latest_checks(entries, positions)
        if x["closed_by"] != "open"
        and (not positions or positions[x["closed_by"]] >= positions[x["raised_by"]])
    }


def apply_chains(entries, positions, kinds):
    """Correct a working copy; report the first failed rule for each closed item."""
    rejected, failures = [], []
    for i, entry in enumerate(entries):
        field = f"dil_named_checks_named.{i}.items"
        bad = rejected_closers(entry["items"], field, kinds)
        bad_indices = {row["index"] for row in bad}
        seen = set()
        for j, item in enumerate(entry["items"]):
            if item["item"] in seen:
                continue
            seen.add(item["item"])
            rejected.extend(row for row in bad if row["index"] == j)
            report, close = item["reported_by"], item["closed_by"]
            if close == "open":
                continue
            reason = None
            if report is None:
                reason = "report_missing"
            elif not (
                report.startswith("A")
                or (report.startswith("R") and kinds.get(report) == "ai_revision")
            ):
                reason = "report_not_ai"
            elif j in bad_indices:
                reason = "closer_not_person"
            elif not all(act in positions for act in (entry["act"], report, close)) or not (
                positions[entry["act"]] < positions[report] < positions[close]
            ):
                reason = "invalid_order"
            if reason:
                failures.append(dict(act=entry["act"], item=item["item"], reason=reason))
                item["closed_by"] = "open"
    return rejected, failures


def corrected_answer(dim, data, context, *, scorer):
    require_scorer(scorer)
    d, record = deepcopy(data), dict(rejected_closers=[], marker_adjustments=[])
    positions, kinds = context["act_positions"], context["act_kinds"]
    first = context["code_facts"]["first_output"]
    first_position = positions[first] if first is not None else float("inf")
    draft11 = scorer == "draft_11"
    if draft11:
        record["timing_drops"] = []

    def before_output(act):
        if draft11:
            return context["code_facts"]["before_output_by_act"][act]
        return positions[act] < first_position

    def after_output(act):
        if draft11:
            return context["code_facts"]["after_output_by_act"][act]
        return not before_output(act)

    def drop(field, reason, predicate, timing_answer=None):
        kept, failed = [], []
        for entry in answer_field(d, field, scorer=scorer):
            if predicate(entry):
                failed.append(deepcopy(entry))
                if draft11 and timing_answer:
                    record["timing_drops"].append(
                        dict(
                            field=field,
                            act=entry if isinstance(entry, str) else entry["act"],
                            answer=timing_answer,
                            value=False,
                        )
                    )
            else:
                kept.append(entry)
        if field in d:
            d[field] = kept
        record[reason] = failed

    if draft11:
        if dim == "description":
            from aiw_scoring.draft11_tiers import NARROW, REMOVED_ITEMS

            for item in NARROW:
                if item in REMOVED_ITEMS:
                    continue
                field = description_fields(scorer=scorer)[int(item.split("_")[1])]
                drop(field, f"late_{field}", lambda act: not before_output(act), "before_any")
        elif dim == "discernment":
            for field in ("dis_fixes_form", "dis_content_changes"):
                drop(field, f"early_{field}", lambda e: not after_output(e["act"]), "after_any")

    if dim == "delegation":
        record["pair_failures"] = []
        for field in ("del_acts_on_findings", "del_directs_on_draft"):
            kept = []
            for entry in answer_field(d, field, scorer=scorer):
                ai, person = entry["ai_act"], entry["person_act"]
                reason = (
                    "ai_act_not_ai"
                    if not (
                        ai.startswith("A")
                        or (ai.startswith("R") and kinds.get(ai) == "ai_revision")
                    )
                    else "person_act_not_person"
                    if not person_act(person, kinds, "MRDS")
                    else "invalid_order"
                    if ai not in positions
                    or person not in positions
                    or positions[ai] >= positions[person]
                    else None
                )
                if reason:
                    record["pair_failures"].append(dict(field=field, reason=reason, **entry))
                else:
                    kept.append(entry)
            if field in d:
                d[field] = kept
        drop(
            "del_asks_approach",
            "late_approach_asks",
            lambda e: not before_output(e["act"]),
            "before_any",
        )
    elif dim == "discernment":
        record["rejected_closers"], record["ai_message_closers"] = correct_issues(
            d["dis_issues"], context
        )
    elif dim == "diligence":
        record["early_named_check_requests"] = []
        if not draft11:
            drop(
                "dil_named_checks",
                "early_named_check_requests",
                lambda e: e["kind"] == "request" and before_output(e["act"]),
            )
        drop(
            "dil_general_checks",
            "early_check_requests",
            lambda e: not after_output(e["act"]),
            "after_any",
        )
        record["early_check_requests"] = [
            *record.pop("early_named_check_requests"),
            *record["early_check_requests"],
        ]
        if "dil_unshared_removals" in d:
            first_mns = context["code_facts"]["first_mns"]
            drop(
                "dil_unshared_removals",
                "early_unshared_removals",
                lambda e: first_mns[e["id"]] is None or positions[e["act"]] <= first_mns[e["id"]],
            )
            record["unshared_early"] = record["early_unshared_removals"]
        rejected, failures = apply_chains(
            answer_field(d, "dil_named_checks", scorer=scorer), positions, kinds
        )
        record["rejected_closers"] = [
            {**r, "field": r["field"].replace("dil_named_checks_named", "dil_named_checks")}
            for r in rejected
        ]
        record["dil_chain_failures"] = failures
        checks = [
            dict(raised_by=e["act"], closed_by=e["act"], item=item, order=0)
            for e in answer_field(d, "dil_source_comparisons", scorer=scorer)
            for item in dict.fromkeys(e["items"])
        ]
        for entry in answer_field(d, "dil_named_checks", scorer=scorer):
            seen = set()
            for item in entry["items"]:
                if item["item"] not in seen:
                    checks.append(
                        dict(
                            raised_by=entry["act"],
                            closed_by=item["closed_by"],
                            item=item["item"],
                            order=1,
                        )
                    )
                    seen.add(item["item"])
        checks.sort(key=lambda e: (positions[e["raised_by"]], e["order"]))
        for check in checks:
            check.pop("order")
        closed = closed_items(checks, positions)
        record.update(
            code_unknown_reasons=context["code_facts"].get("diligence_unknown_reasons", []),
            latest_checks=latest_checks(checks, positions),
            closed_items=sorted(closed),
            closes_one=bool(closed),
            closes_every=bool(checks) and len(closed) == len({e["item"] for e in checks}),
            msg_with_final_open=context["code_facts"]["msg_with_final_open"],
            neither_edits=[
                e
                for e in answer_field(d, "dil_hand_edits", scorer=scorer)
                if e["effect"] == "neither"
            ],
        )
    return d, record


def derive_v6(dim, data, facts, final_count, context, *, scorer):
    require_scorer(scorer)
    corrected, record = corrected_answer(dim, data, context, scorer=scorer)
    record["marker_adjustments"] = reconcile_markers(
        dim, data, corrected, facts, context, record, scorer=scorer
    )
    status = statuses(dim, corrected, facts, context, scorer=scorer)
    predicates = rules(dim, corrected, facts, context, scorer=scorer)
    if scorer == "draft_11":
        from aiw_scoring.draft11_tiers import FILENAME, load_frozen_tiers
        from aiw_scoring.step_prompts_v6 import BASELINE

        tiers = load_frozen_tiers(BASELINE / FILENAME, allow_pending=True)
        if "des_2" not in tiers:
            from aiw_scoring.draft11_tiers import require_final_tiers

            require_final_tiers(BASELINE / FILENAME)
            status.pop("des_2", None)
    else:
        tiers = load_tiers(library_items=("dil_4",) if facts.get("must_not_share") else ())
    items = [
        dict(id=item, **tiers[item], status=status[item], acts=predicates[item]["acts"])
        for item in active_items(dim, facts, scorer=scorer)
        if item != "dis_8_10" and (item != "des_2" or item in tiers)
    ]
    if dim == "discernment":
        steps = {item: status[item] for item in ISSUE_STEPS}
        items.append(
            dict(
                id="dis_8_10",
                kind="graded",
                points_possible=3,
                points_earned=sum(s == "yes" for s in steps.values()),
                points_unknown=sum(s == "cannot_assess" for s in steps.values()),
                hard_tier=tiers["dis_10"]["tier"],
                steps=steps,
                acts=predicates["dis_8"]["acts"],
            )
        )
    if dim == "diligence":
        for item in items:
            if (
                item["id"] in ("dil_6", "dil_7", "dil_8")
                and item["status"] == "cannot_assess"
                and record["code_unknown_reasons"]
            ):
                item["reason_codes"] = list(record["code_unknown_reasons"])

    def gate(item):
        return "cannot_assess" if status[item] == "cannot_assess" else status[item] == "yes"

    fault_ids = {
        "description": ("des_15", "des_18", *(("des_21",) if "des_off_topic" in data else ())),
        "delegation": ("del_12",),
        "discernment": ("dis_11",),
        "diligence": (),
    }[dim]
    faults = {item: gate(item) for item in fault_ids}
    floor = gate("des_1") if dim == "description" else None
    leak = gate("dil_5") if dim == "diligence" else False
    if dim == "description":
        record["des_12"] = dict(
            m=len(data["des_requests"]), t=sum(e["targeted"] for e in data["des_requests"])
        )
    result = dict(
        steps_version=6,
        scorer=scorer,
        items=items,
        item_statuses=status,
        floor=floor,
        faults=faults,
        leak=leak,
        gates={
            item: dict(status=status[item], acts=predicates[item]["acts"])
            for item in (*fault_ids, *(("dil_5",) if dim == "diligence" else ()))
        },
        cannot_assess=deepcopy(corrected["cannot_assess_items"]),
        raw_answer=deepcopy(data),
        joined_answer=corrected,
        record=record,
        **(
            dict(
                level=None,
                score=None,
                earned=None,
                possible=None,
                lower_bound=False,
                reasons=["pending_tiers"],
            )
            if any(item.get("tier") == "pending" for item in items)
            else derive_level(items, floor, faults, leak)
        ),
        **record,
    )
    if dim == "diligence":
        result["code_facts"] = deepcopy(context["code_facts"])
    return result
