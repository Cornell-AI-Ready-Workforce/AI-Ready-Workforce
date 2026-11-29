"""Timing, ordered-relation and closure corrections selected by rubric structure."""

from copy import deepcopy

from aiw_scoring.evidence_primitives import active, item_rows
from aiw_scoring.library_selection import judge_sources


def _person(act, kinds, prefixes="MRDS"):
    allowed = {
        "M": {"person_message", "person_answer"},
        "R": {"person_edit", "person_restore"},
        "D": {"deliverable_choice"},
        "S": {"submission"},
    }
    return bool(act) and act[0] in prefixes and kinds.get(act) in allowed.get(act[0], set())


def ordered_pairs(entries, field, context):
    kept, failures = [], []
    positions, kinds = context["act_positions"], context["act_kinds"]
    for entry in entries:
        ai, person = entry["ai_act"], entry["person_act"]
        reason = (
            "ai_act_not_ai"
            if not (ai.startswith("A") or (ai.startswith("R") and kinds.get(ai) == "ai_revision"))
            else "person_act_not_person"
            if not _person(person, kinds)
            else "invalid_order"
            if ai not in positions or person not in positions or positions[ai] >= positions[person]
            else None
        )
        if reason:
            failures.append(dict(field=field, reason=reason, **entry))
        else:
            kept.append(entry)
    return kept, failures


def correct_issues(entries, field, context, allowed):
    rejected, ai_messages = [], []
    positions, kinds = context["act_positions"], context["act_kinds"]
    prefixes = {
        "R": {"ai_revision", "person_edit", "person_restore"},
        "M": {"person_message", "person_answer"},
        "A": {"ai_message"},
    }
    for index, entry in enumerate(entries):
        close, raised = entry["closed_by"], entry["raised_by"]
        if close in ("open", "unknown"):
            continue
        if context.get('discernment_final_state') and close in context['present_final_ids']:
            continue
        row = dict(field=field, index=index, act=close, kind=kinds.get(close, "missing"))
        if (
            kinds.get(close) not in set(allowed) & prefixes.get(close[:1], set())
            or positions[close] <= positions[raised]
        ):
            rejected.append(row)
            entry["closed_by"] = "open"
        elif close.startswith("A"):
            ai_messages.append(row)
    return rejected, ai_messages


def named_chains(entries, field, context, allowed):
    rejected, failures = [], []
    positions, kinds = context["act_positions"], context["act_kinds"]
    for index, entry in enumerate(entries):
        seen = set()
        for j, item in enumerate(entry.get("items", ())):
            if item["item"] in seen:
                continue
            seen.add(item["item"])
            report, close = item["reported_by"], item["closed_by"]
            if close == "open":
                continue
            bad = kinds.get(close) not in allowed
            if bad:
                rejected.append(
                    dict(
                        field=f"{field}.{index}.items",
                        index=j,
                        act=close,
                        kind=kinds.get(close, "missing"),
                    )
                )
            reason = (
                "report_missing"
                if report is None
                else "report_not_ai"
                if not (
                    report.startswith("A")
                    or (report.startswith("R") and kinds.get(report) == "ai_revision")
                )
                else "closer_not_person"
                if bad
                else "invalid_order"
                if not all(act in positions for act in (entry["act"], report, close))
                or not (positions[entry["act"]] < positions[report] < positions[close])
                else None
            )
            if reason:
                failures.append(dict(act=entry["act"], item=item["item"], reason=reason))
                item["closed_by"] = "open"
    return rejected, failures


def check_records(entries, context):
    checks = []
    positions = context["act_positions"]
    for entry in entries:
        seen = set()
        for item in entry.get("items", ()):
            if item["item"] not in seen:
                checks.append(
                    dict(raised_by=entry["act"], closed_by=item["closed_by"], item=item["item"])
                )
                seen.add(item["item"])
    checks.sort(key=lambda entry: positions[entry["raised_by"]])
    latest = {}
    for entry in checks:
        previous = latest.get(entry["item"])
        if previous is None or positions[entry["raised_by"]] >= positions[previous["raised_by"]]:
            latest[entry["item"]] = entry
    closed = {
        entry["item"]
        for entry in latest.values()
        if entry["closed_by"] != "open"
        and positions[entry["closed_by"]] >= positions[entry["raised_by"]]
    }
    return dict(
        latest_checks=list(latest.values()),
        closed_items=sorted(closed),
        closes_one=bool(closed),
        closes_every=bool(checks) and len(closed) == len({entry["item"] for entry in checks}),
    )


def correct_evidence(spec, dim, data, facts, context):
    d = deepcopy(data)
    sources = judge_sources(spec, dim, facts)
    records = [
        row
        for row in spec.specification["records"]
        if row["dimension"] in (dim, "all") and active(row, facts)
    ]
    generated_fields = {
        field
        for row in records
        if row["reduce"]["kind"] in ("correction", "check_chains")
        for field in row["fields"]
    }
    record = dict(rejected_closers=[], marker_adjustments=[], timing_drops=[])
    positions, code = context["act_positions"], context["code_facts"]
    for name in sources:
        if name not in d:
            raise ValueError(f"evidence_missing_source: {name}")
    for row in item_rows(spec, dim, facts):
        field = row["source"]
        for filter_name in row["filters"]:
            policy = spec.policies["filters"][filter_name]
            if policy["kind"] != "timing" or policy["boundary"] != "first_ai_revision_per_file":
                continue
            side = policy["side"]
            index = "before_output_by_act" if side == "before" else "after_output_by_act"
            dropped, kept = [], []
            for entry in d[field]:
                act = entry if isinstance(entry, str) else entry["act"]
                if code[index][act]:
                    kept.append(entry)
                else:
                    dropped.append(deepcopy(entry))
                    record["timing_drops"].append(
                        dict(field=field, act=act, answer=f"{side}_any", value=False)
                    )
            d[field] = kept
            name = f"{'late' if side == 'before' else 'early'}_{field}"
            if name in generated_fields:
                record[name] = dropped
            elif "early_check_requests" in generated_fields:
                record.setdefault("early_check_requests", []).extend(dropped)
    ordered_sources = [
        (name, source)
        for protected in (True, False)
        for name, source in sources.items()
        if (source["kind"] == "protected_content") is protected
    ]
    for name, source in ordered_sources:
        if source["wire"] == "pairs":
            d[name], failures = ordered_pairs(d[name], name, context)
            record.setdefault("pair_failures", []).extend(failures)
        elif source["kind"] == "issue_chain":
            record["rejected_closers"], record["ai_message_closers"] = correct_issues(
                d[name], name, context, spec.policies["evidence"]["issue_closers"]
            )
        elif source["kind"] == "protected_content":
            first = code.get("first_mns", {})
            early = [
                entry
                for entry in d[name]
                if first[entry["id"]] is None or positions[entry["act"]] <= first[entry["id"]]
            ]
            d[name] = [entry for entry in d[name] if entry not in early]
            record["early_unshared_removals"] = deepcopy(early)
            record["unshared_early"] = deepcopy(early)
        elif source["kind"] == "named_check":
            record["rejected_closers"], record["dil_chain_failures"] = named_chains(
                d[name], name, context, spec.policies["evidence"]["check_closers"]
            )
    if "late_approach_asks" in generated_fields:
        record.setdefault("late_approach_asks", [])
    if "code_unknown_reasons" in generated_fields:
        record["code_unknown_reasons"] = list(code.get("diligence_unknown_reasons", []))
    for row in records:
        kind, field = row["reduce"]["kind"], row["source"]
        if kind == "check_chains":
            values = check_records(d[field], context)
            record.update({name: value for name, value in values.items() if name in row["fields"]})
        elif kind == "request_counts":
            record[row["fields"][0]] = dict(
                m=len(data[field]), t=sum(entry["targeted"] for entry in data[field])
            )
        elif kind == "copy":
            for output in row["fields"]:
                if output != field:
                    record[output] = deepcopy(data[field])
    if "code_unknown_reasons" in generated_fields:
        record["code_unknown_reasons"] = list(code.get("diligence_unknown_reasons", []))
        record["msg_with_final_open"] = deepcopy(code["msg_with_final_open"])
        edits = next(
            (d[name] for name, source in sources.items() if source["kind"] == "hand_edit"), ()
        )
        record["neither_edits"] = [entry for entry in edits if entry["effect"] == "neither"]
    # Declared correction fields without an emitting operation remain empty.
    # Do not initialize from a set: record insertion order is wire-visible.
    for row in records:
        if row["reduce"]["kind"] in ("correction", "check_chains"):
            for field in row["fields"]:
                record.setdefault(field, [])
    return d, record
