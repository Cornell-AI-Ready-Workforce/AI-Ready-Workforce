"""Synthetic kinds and facts for L399; no stored participant material."""

# kind, id, parsed label, permitted closer
KINDS = [
    ("person_message", "M1", "Person message", True),
    ("person_answer", "M2", "Person answer to P1", True),
    ("person_edit", "R1", "Person edit saved", True),
    ("person_restore", "R2", "Person restored", True),
    ("deliverable_choice", "D1", "Person chose Plan", True),
    ("submission", "S", "Person submitted", True),
    ("opened", "F1", "Person opened Plan", False),
    ("viewed", "F2", "Person viewed Plan", False),
    ("ai_message", "A1", "AI message", False),
    ("ai_question", "A2", "AI question", False),
    ("ai_change", "A3", "AI change to Plan", False),
    ("ai_revision", "R3", "AI revision", False),
    ("platform_prompt", "P1", "Platform prompt", False),
    ("added_to_chat", "F3", "Person added Plan", False),
    ("removed_from_chat", "F4", "Person removed Plan", False),
    ("person_stop", "C1", "Person stopped the AI's reply to M1 (stopped)", False),
    ("ai_no_reply", "X1", "AI did not reply to M1 (failed)", False),
    ("other", "F5", "Synthetic unknown event", False),
    ("missing", "?", "MISSING: trace event", False),
    ("revision_unplaced", "R4", "Revision (not in trace)", False),
    ("starting", "R0", None, False),
    ("missing", "F999", None, False),
]


def packet():
    return (
        "## Starting deliverables\n"
        "**R0** · Plan · starting template · `00000000-0000-4000-8000-000000000001`\n"
        "## Trace\n"
        + "".join(f"**{act}** · 00:00 · {label}\n" for _, act, label, _ in KINDS if label)
    )
