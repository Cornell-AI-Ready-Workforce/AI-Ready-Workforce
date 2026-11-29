"""Discernment issue states and the draft 7 closer set (D13, D22)."""

DISCERNMENT_CLOSERS = {
    "R": {"ai_revision", "person_edit", "person_restore"},
    "M": {"person_message", "person_answer"},
    "A": {"ai_message"},
}


def issue_errors(data, context):
    positions, failures = context["act_positions"], context["failed_turns"]
    errors = []
    for i, entry in enumerate(data["dis_issues"]):
        raised, closed, failed = (entry[k] for k in ("raised_by", "closed_by", "failed_turn"))
        for name, act in (("raised_by", raised), ("closed_by", closed)):
            if act not in ("open", "unknown") and act not in positions:
                errors.append(dict(field=f"dis_issues.{i}.{name}", error="unknown_closure_act"))
        unknown = closed == "unknown"
        message = failures.get(failed)
        if (unknown != (failed is not None)) or (
            unknown
            and (
                context["case"] != 2
                or failed not in failures
                or failed not in positions
                or message not in positions
                or raised not in positions
                or positions[message] < positions[raised]
            )
        ):
            errors.append(dict(field=f"dis_issues.{i}", error="invalid_issue_state"))
    return errors


def correct_issues(entries, context):
    positions, kinds = context["act_positions"], context["act_kinds"]
    rejected, ai_messages = [], []
    for i, entry in enumerate(entries):
        close, raised = entry["closed_by"], entry["raised_by"]
        if close in ("open", "unknown"):
            continue
        row = dict(field="dis_issues", index=i, act=close, kind=kinds.get(close, "missing"))
        if (
            kinds.get(close) not in DISCERNMENT_CLOSERS.get(close[:1], set())
            or positions[close] <= positions[raised]
        ):
            rejected.append(row)
            entry["closed_by"] = "open"
        elif close.startswith("A"):
            ai_messages.append(row)
    return rejected, ai_messages
