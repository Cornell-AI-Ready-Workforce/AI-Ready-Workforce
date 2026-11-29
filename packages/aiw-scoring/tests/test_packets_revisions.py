"""Packet revisions, change links and C/X numbering (split from test_packets.py for size)."""

from collections import Counter

import pytest
from test_packets import event, render, trace, turn_event

from aiw_scoring.dead_turns import detect_dead_turns


@pytest.mark.parametrize(
    ("wait", "label"),
    [
        (44.4, "44 s"),
        (44.6, "45 s"),
        (119, "119 s"),
        (119.6, "2 min 0 s"),
        (260, "4 min 20 s"),
        (3599.6, "60 min"),
        (3720, "62 min"),
    ],
)
def test_rendered_wait_units(wait, label):
    text, _ = render(trace(turn_event("assistant_turn_cancelled", wait + 2)))
    assert f"the person stopped the turn after {label}; no later AI turn completed)" in text


@pytest.mark.parametrize(
    "link", ["assistant_changeset_prepared", "assistant_changeset_prepare_completed"]
)
def test_changeset_links_span_session_but_exclude_person_saves_and_unapplied_changes(link):
    events = [
        turn_event("assistant_turn_started", 1),
        turn_event(link, 2, changeset_id="saved"),
        event(
            "changeset_applied",
            3,
            changeset_id="saved",
            status="applied",
            revisions=[{"revision_id": "ai-save"}],
        ),
        event("artifact_revision_saved", 4, changeset_id="saved", revision_id="person-save"),
        event(
            "changeset_applied",
            5,
            changeset_id="unlinked",
            status="applied",
            revisions=[{"revision_id": "unlinked-save"}],
        ),
        event(
            "changeset_applied",
            6,
            changeset_id="saved",
            status="failed",
            revisions=[{"revision_id": "unapplied-save"}],
        ),
        turn_event("assistant_turn_failed", 7),
        event(
            "changeset_applied",
            8,
            changeset_id="saved",
            status="applied",
            revisions=[{"revision_id": "late-save"}],
        ),
    ]
    assert detect_dead_turns(events)[1][0].change_revision_ids == ["ai-save", "late-save"]


def test_c_and_x_numbering_follows_trace_order_and_header_order():
    synthetic = trace(
        turn_event("assistant_turn_started", 3, "cancel-first"),
        turn_event("assistant_turn_cancelled", 4, "cancel-first"),
        turn_event("assistant_turn_cancelled", 5),
        turn_event("assistant_turn_started", 6, "success"),
        turn_event("assistant_turn_completed", 7, "success"),
        turn_event("assistant_turn_started", 8, "last"),
        turn_event("assistant_turn_failed", 9, "last"),
    )
    text, stats = render(synthetic)
    assert (
        "AI turns that did not complete: 1 (X1).\n\n"
        "Person stops followed by a later AI reply: 2 (C1, C2)."
    ) in text
    assert text.index("**C1** · 00:04") < text.index("**C2** · 00:05") < text.index("**X1**")
    assert stats.dead_turns == Counter(cancelled=2, failed=1)
    assert stats.recovered_turns == 2 and stats.session_class == "no_output"
