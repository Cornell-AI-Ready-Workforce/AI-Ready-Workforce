"""L399 evidence checks for replay and future derivation; version 4 does not use them."""

# Opened and viewed record access, not a person act that can use the AI's report.
CLOSER_KINDS = frozenset(
    {
        "person_message",
        "person_answer",
        "person_edit",
        "person_restore",
        "deliverable_choice",
        "submission",
    }
)
CLOSER_RULE = "L399_person_closers"
ITEM_FIELDS = {
    "discernment": ("dis_reasoned", "dis_issues", "dis_standing_wrong", "dis_unreasoned_edits"),
    "diligence": ("dil_checks", "dil_comparisons"),
}


def rejected_closers(entries, field, act_kinds):
    """Return rejected closer references without changing entries or reporting open checks."""
    return [
        dict(
            field=field,
            index=i,
            act=entry["closed_by"],
            kind=act_kinds.get(entry["closed_by"], "missing"),
        )
        for i, entry in enumerate(entries)
        if entry["closed_by"] != "open" and act_kinds.get(entry["closed_by"]) not in CLOSER_KINDS
    ]


def facts_sheet_errors(dimension, answer, facts):
    """Check only facts-sheet membership; other shape and citation checks stay separate."""
    fields = ITEM_FIELDS.get(dimension, ())
    allowed = {
        item["id"] for group in facts.get("things_that_matter", []) for item in group["items"]
    }
    allowed.update(item["id"] for item in facts.get("requirements", []))
    key, error = "item", "unknown_item_id"
    if dimension == "delegation":
        fields = ("del_choices",)
        allowed = {item["id"] for item in facts["open_choices"]}
        key, error = "id", "unknown_choice_id"
    return [
        dict(field=f"{field}.{i}.{key}", error=error)
        for field in fields
        for i, entry in enumerate(answer.get(field, []))
        if not (field == "dis_reasoned" and entry[key] is None) and entry[key] not in allowed
    ]
