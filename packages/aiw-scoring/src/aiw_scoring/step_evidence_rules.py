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
