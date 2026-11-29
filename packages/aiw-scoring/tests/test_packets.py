"""Packet failure markers and census counts from synthetic events only."""

from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest

from aiw_scoring.dead_turns import detect_dead_turns, first_output_position, session_class
from aiw_scoring.packets import Trace, render_packet
from aiw_scoring.rating_packet import parse_packet

START = datetime(2026, 10, 27, tzinfo=UTC)


def event(kind, second, **payload):
    return {
        "session_id": "synthetic-session",
        "event_type": kind,
        "stream_position": second,
        "occurred_at": (START + timedelta(seconds=second)).isoformat(),
        "actor": "system",
        "payload": payload,
    }


def turn_event(kind, second, turn="turn-1", **payload):
    return event(kind, second, assistant_turn_id=turn, **payload)


def trace(*steps):
    return Trace(
        session={
            "policy": {
                "cowork_brief": {
                    "title": "Synthetic task",
                    "objective": "Write a plan.",
                    "primary_source": {"label": "Request"},
                    "deliverables": [{"key": "plan", "label": "Plan"}],
                }
            }
        },
        events=[
            event("session_started", 0),
            event("workspace_message_appended", 1, message_id="request"),
            turn_event("assistant_turn_started", 2, request_message_id="request"),
            *steps,
            event(
                "session_submitted",
                600,
                source="candidate_submit",
                workspace_deliverables=[
                    {"deliverable_key": "plan", "artifact_id": "plan", "revision_id": "bbbb"}
                ],
            ),
        ],
        messages={"request": {"role": "candidate", "body": "Draft a plan.", "metadata": {}}},
        artifacts={
            "source": {"artifact_id": "source", "title": "sources/Request", "status": "source"},
            "plan": {"artifact_id": "plan", "title": "Plan", "status": "draft"},
        },
        revisions={
            "aaaa": {
                "revision_id": "aaaa",
                "artifact_id": "source",
                "creation_reason": "system_seed",
                "content": "Plan a synthetic meeting.",
            },
            "bbbb": {
                "revision_id": "bbbb",
                "artifact_id": "plan",
                "creation_reason": "import",
                "content": "Synthetic template",
            },
        },
    )


def render(synthetic):
    return render_packet(synthetic, "synthetic-session", 1, "Diligence", "synthetic", None)


@pytest.fixture
def unplaced_revision():
    return {
        "revision_id": "cccc",
        "artifact_id": "plan",
        "creation_reason": "candidate_edit",
        "content": "A hand-written plan.",
        "parent_revision_id": "bbbb",
        "revision_number": 2,
        "created_at": (START + timedelta(seconds=500)).isoformat(),
    }


@pytest.mark.parametrize("submitted", [True, False])
def test_completed_turn_has_no_failure_marker(unplaced_revision, submitted):
    synthetic = trace(
        turn_event("assistant_turn_cancelled", 3),
        turn_event("assistant_turn_completed", 4),
    )
    synthetic.revisions["cccc"] = unplaced_revision
    if not submitted:
        synthetic.events.pop()
    text, stats = render(synthetic)
    assert "**X" not in text
    assert "AI turns that did not complete:" not in text
    assert next(line for line in text.splitlines() if line.startswith("Ids: ")) == (
        "Ids: M person message; P platform prompt sent with one tap; A AI message or AI change; "
        "R deliverable revision; F person file event; D person deliverable choice; "
        "C person stop of an AI reply that the AI answered later; "
        "X AI turn that did not complete; S submission. "
        "Times are minutes:seconds from the session start."
    )
    submission = "**S**" if submitted else "MISSING: session_submitted event"
    assert text.index(submission) < text.index("MISSING: trace event for revision cccc")
    assert stats.ai_turns == 1 and stats.dead_turns == Counter()


@pytest.mark.parametrize("recovered", [False, True])
@pytest.mark.parametrize("kind", ["cancelled", "failed", "silent"])
def test_dead_turn_family_text_and_position(kind, recovered):
    terminal = (
        turn_event("assistant_workspace_tool_requested", 12, tool_name="read")
        if kind == "silent"
        else turn_event(f"assistant_turn_{kind}", 12, error_code="INTERNAL", stage="endpoint")
    )
    steps = [terminal, event("workspace_message_appended", 15, message_id="request")]
    if recovered:
        steps += [
            turn_event("assistant_turn_started", 20, "turn-2"),
            turn_event("assistant_turn_completed", 21, "turn-2"),
        ]
    text, stats = render(trace(*steps))
    prefix = "C" if kind == "cancelled" and recovered else "X"
    closing = "a later AI turn completed" if recovered else "no later AI turn completed"
    reasons = {
        "cancelled": "the person stopped the turn after 10 s",
        "failed": "turn failed after 10 s",
        "silent": "no reply arrived; last recorded step: read requested",
    }
    label = (
        "Person stopped the AI's reply to M1 after 10 s"
        if prefix == "C"
        else f"AI did not reply to M1 ({reasons[kind]}; {closing})"
    )
    assert f"**{prefix}1** · 00:12 · {label}" in text
    assert text.index("**M1**") < text.index(f"**{prefix}1**") < text.index("**M2**")
    header = (
        "Person stops followed by a later AI reply"
        if prefix == "C"
        else "AI turns that did not complete"
    )
    assert f"{header}: 1 ({prefix}1)." in text
    assert ("AI turns that did not complete:" in text) == (prefix == "X")
    assert ("Person stops followed by a later AI reply:" in text) == (prefix == "C")
    assert "INTERNAL" not in text and "endpoint" not in text
    assert stats.ai_turns == 1 + recovered and stats.dead_turns == Counter({kind: 1})
    assert stats.recovered_turns == int(recovered)
    assert stats.session_class == ("recovered" if recovered else "no_output")
    assert stats.ai_output is False


@pytest.mark.parametrize("recovered", [False, True])
@pytest.mark.parametrize("kind", ["cancelled", "failed", "silent"])
def test_anchor_after_submission_is_clamped_before_submission(kind, recovered, unplaced_revision):
    synthetic = trace()
    anchor = (
        turn_event("assistant_workspace_tool_requested", 601, tool_name="write")
        if kind == "silent"
        else turn_event(f"assistant_turn_{kind}", 601)
    )
    synthetic.events += [
        anchor,
        event("workspace_message_appended", 602, message_id="request"),
    ]
    if recovered:
        synthetic.events += [
            turn_event("assistant_turn_started", 603, "later"),
            turn_event("assistant_turn_completed", 604, "later"),
        ]
    synthetic.revisions["cccc"] = unplaced_revision
    text, stats = render(synthetic)
    entries = parse_packet(text)["trace"]
    prefix = "C" if kind == "cancelled" and recovered else "X"
    assert [entry["id"] for entry in entries][-3:] == [f"{prefix}1", "S", "R2"]
    assert entries[-3]["time"] == entries[-2]["time"] == "10:00"
    assert parse_packet(text)["person_stops" if prefix == "C" else "ai_failures"] == [f"{prefix}1"]
    assert "**M2**" not in text
    assert stats.dead_turns == Counter({kind: 1}) and stats.after_submit == 1


@pytest.mark.parametrize("recovered", [False, True])
@pytest.mark.parametrize("kind", ["cancelled", "failed", "silent"])
def test_turn_starting_after_submission_has_no_entry_and_counts_as_omitted(kind, recovered):
    synthetic = trace(turn_event("assistant_turn_completed", 3))
    synthetic.events += [
        turn_event("assistant_turn_started", 601, "late-turn", request_message_id="request")
    ]
    if kind != "silent":
        synthetic.events.append(turn_event(f"assistant_turn_{kind}", 602, "late-turn"))
    if recovered:
        synthetic.events += [
            turn_event("assistant_turn_started", 603, "later"),
            turn_event("assistant_turn_completed", 604, "later"),
        ]
    text, stats = render(synthetic)
    assert "**X" not in text and "**C" not in text
    assert "AI turns that did not complete:" not in text
    assert parse_packet(text)["trace"][-1]["id"] == "S"
    assert stats.after_submit == 1
    assert stats.dead_turns == Counter({kind: 1})
    assert stats.recovered_turns == 0
    assert stats.session_class == "clean"
    _, dead = detect_dead_turns(synthetic.events)
    assert session_class(dead, first_output_position(synthetic.events)) == "clean"


@pytest.mark.parametrize("has_reply", [False, True])
def test_completed_turn_after_submission_only_counts_its_reply_as_omitted(has_reply):
    synthetic = trace(turn_event("assistant_turn_completed", 3))
    synthetic.events += [
        turn_event("assistant_turn_started", 601, "late-turn", request_message_id="request"),
        turn_event("assistant_turn_completed", 602, "late-turn"),
    ]
    if has_reply:
        synthetic.events.append(event("workspace_message_appended", 603, message_id="reply"))
        synthetic.messages["reply"] = {
            "role": "assistant",
            "body": "A late synthetic reply.",
            "metadata": {},
        }
    text, stats = render(synthetic)
    assert "**X" not in text
    assert "A late synthetic reply." not in text
    assert stats.after_submit == (1 if has_reply else 0)
    assert stats.dead_turns == Counter()


@pytest.mark.parametrize(
    ("kind", "tool", "step"),
    [
        (None, None, "turn started"),
        ("assistant_message", None, "message checked"),
        *[
            (f"assistant_workspace_tool_{status}", tool, f"{tool} {status}")
            for tool in ("read", "write", "edit", "todo")
            for status in ("requested", "completed")
        ],
        ("assistant_changeset_prepared", None, "change prepared"),
        ("assistant_changeset_prepare_completed", None, "change prepared"),
        ("assistant_changeset_prepare_failed", None, "change preparation failed"),
        ("assistant_turn_resume_claimed", None, "resume claimed"),
    ],
)
def test_silent_turn_is_marked_at_its_last_step_or_start(kind, tool, step):
    steps = [] if kind is None else [turn_event(kind, 3, tool_name=tool)]
    text, stats = render(
        trace(*steps, event("workspace_message_appended", 20, message_id="request"))
    )
    at = "00:02" if kind is None else "00:03"
    marker = (
        f"**X1** · {at} · AI did not reply to M1 (no reply arrived; last recorded step: {step}; "
        "no later AI turn completed)"
    )
    assert marker in text
    assert text.index("**M1**") < text.index("**X1**") < text.index("**M2**")
    assert stats.ai_turns == 1 and stats.dead_turns == Counter(silent=1)


def test_silent_turn_is_marked_at_last_step_before_the_next_turn():
    synthetic = trace(
        turn_event("assistant_workspace_tool_requested", 3, tool_name="write"),
        event("workspace_message_appended", 30, message_id="request-2"),
        turn_event("assistant_turn_started", 31, "turn-2", request_message_id="request-2"),
        event("workspace_message_appended", 40, message_id="reply"),
        turn_event("assistant_turn_completed", 41, "turn-2"),
    )
    synthetic.messages.update(
        {
            "request-2": {"role": "candidate", "body": "Try again.", "metadata": {}},
            "reply": {"role": "assistant", "body": "A synthetic reply.", "metadata": {}},
        }
    )
    text, stats = render(synthetic)
    assert "**X1** · 00:03 · AI did not reply to M1" in text
    assert text.index("**X1**") < text.index("**M2**") < text.index("**A1**")
    assert "A synthetic reply." in text
    assert stats.ai_turns == 2 and stats.dead_turns == Counter(silent=1)


def test_missing_request_and_multiple_failure_ids():
    synthetic = trace(
        turn_event("assistant_turn_cancelled", 3),
        turn_event("assistant_turn_started", 4, "turn-2", request_message_id="absent"),
        turn_event("assistant_turn_failed", 5, "turn-2"),
    )
    text, stats = render(synthetic)
    assert "AI turns that did not complete: 2 (X1, X2)." in text
    assert (
        "**X2** · 00:05 · AI did not reply to the person's message "
        "(turn failed after 1 s; no later AI turn completed)"
    ) in text
    assert stats.missing == Counter(message=1)
    assert stats.ai_turns == 2 and stats.dead_turns == Counter(cancelled=1, failed=1)


@pytest.mark.parametrize(
    ("kind", "tool"),
    [
        ("assistant_unknown", None),
        ("assistant_changeset_prepare_requested", None),
        ("assistant_workspace_tool_requested", "unknown"),
        ("assistant_workspace_tool_completed", None),
    ],
)
def test_unmapped_last_step_raises(kind, tool):
    with pytest.raises(ValueError, match="unmapped") as error:
        render(trace(turn_event(kind, 3, tool_name=tool)))
    assert kind in str(error.value)
    assert repr(tool) in str(error.value)


@pytest.mark.parametrize(
    ("kind", "at", "cancelled_at", "wait", "fallback"),
    [
        ("cancelled", 100, 46.4, 44.4, False),
        ("cancelled", 100, None, 98, True),
        ("failed", 14, None, 12, False),
        ("silent", 12.75, None, 10.75, False),
    ],
)
def test_detection_waits_and_cancel_timestamp_fallback(kind, at, cancelled_at, wait, fallback):
    payload = {}
    if cancelled_at is not None:
        payload["cancelled_at"] = (START + timedelta(seconds=cancelled_at)).isoformat()
    terminal = (
        turn_event("assistant_workspace_tool_requested", at, tool_name="read")
        if kind == "silent"
        else turn_event(f"assistant_turn_{kind}", at, **payload)
    )
    synthetic = trace(terminal)
    count, dead = detect_dead_turns(reversed(synthetic.events))
    assert count == 1 and len(dead) == 1
    assert dead[0].kind == kind
    assert dead[0].wait_seconds == pytest.approx(wait)
    assert dead[0].wait_fallback is fallback
    _, stats = render(synthetic)
    assert stats.cancel_wait_fallbacks == int(fallback)


def test_recovery_uses_the_completed_turn_start_not_its_completion_position():
    events = [
        turn_event("assistant_turn_started", 1, "earlier"),
        turn_event("assistant_turn_started", 2, "dead"),
        turn_event("assistant_turn_completed", 3, "earlier"),
        turn_event("assistant_turn_started", 4, "later-unfinished"),
    ]
    count, dead = detect_dead_turns(reversed(events))
    assert count == 3
    assert [turn.recovered for turn in dead] == [False, False]
    events.append(turn_event("assistant_turn_completed", 5, "later-unfinished"))
    count, dead = detect_dead_turns(events)
    assert count == 3 and len(dead) == 1 and dead[0].recovered


@pytest.mark.parametrize("tool", ["write", "edit"])
def test_first_output_requires_completed_deliverable_change(tool):
    events = [
        turn_event("assistant_turn_completed", 1),
        turn_event("assistant_turn_completed", 2, tool_name=tool),
        turn_event("assistant_turn_completed", 3, changeset_id="chat-only"),
        turn_event("assistant_turn_completed", 4, tool_name="read", changeset_id="read"),
        event("changeset_applied", 5, changeset_id="not-completed", status="applied"),
    ]
    assert first_output_position(events) is None
    events += [
        turn_event("assistant_turn_completed", 6, tool_name=tool, changeset_id="output"),
        turn_event("assistant_turn_completed", 7, tool_name=tool, changeset_id="later"),
    ]
    assert first_output_position(reversed(events)) == 6


@pytest.mark.parametrize(
    ("has_dead", "recovered", "output", "expected"),
    [
        (False, False, False, "clean"),
        (False, False, True, "clean"),
        (True, True, False, "recovered"),
        (True, True, True, "recovered"),
        (True, False, False, "no_output"),
        (True, False, True, "output_then_failure"),
    ],
)
def test_session_classes_and_packet_stats(has_dead, recovered, output, expected):
    steps = [] if has_dead else [turn_event("assistant_turn_completed", 3)]
    if recovered or output:
        steps += [
            turn_event("assistant_turn_started", 4, "later"),
            turn_event(
                "assistant_turn_completed",
                5,
                "later",
                **({"tool_name": "write", "changeset_id": "output"} if output else {}),
            ),
        ]
    if has_dead and not recovered and output:
        steps.append(turn_event("assistant_turn_started", 6, "last-unfinished"))
    synthetic = trace(*steps)
    _, dead = detect_dead_turns(synthetic.events)
    assert session_class(dead, first_output_position(synthetic.events)) == expected
    _, stats = render(synthetic)
    assert stats.session_class == expected and stats.ai_output is output


@pytest.mark.parametrize("kind", ["cancelled", "failed", "silent"])
@pytest.mark.parametrize("recovered", [False, True])
def test_dead_turn_saved_revisions(kind, recovered, unplaced_revision):
    steps = [
        turn_event("assistant_changeset_prepared", 3, changeset_id="saved"),
        turn_event("assistant_changeset_prepare_completed", 4, changeset_id="saved"),
        event(
            "changeset_applied",
            5,
            changeset_id="saved",
            status="applied",
            revisions=[
                {"artifact_id": "plan", "revision_id": "cccc"},
                {"artifact_id": "plan", "revision_id": "dddd"},
            ],
        ),
    ]
    if kind != "silent":
        steps.append(turn_event(f"assistant_turn_{kind}", 12))
    if recovered:
        steps += [
            turn_event("assistant_turn_started", 20, "later"),
            turn_event("assistant_turn_completed", 21, "later"),
        ]
    synthetic = trace(*steps)
    synthetic.changesets["saved"] = {"note": None}
    synthetic.revisions.update(
        {
            "cccc": unplaced_revision,
            "dddd": {**unplaced_revision, "revision_id": "dddd"},
        }
    )
    _, dead = detect_dead_turns(synthetic.events)
    assert dead[0].change_revision_ids == ["cccc", "dddd"]
    if kind == "silent":
        assert dead[0].anchor["event_type"] == "changeset_applied"
        assert dead[0].anchor["stream_position"] == 5
        assert dead[0].last_step == "change prepared"
        assert dead[0].wait_seconds == 2
    text, stats = render(synthetic)
    assert not stats.missing
    marker = "C1" if kind == "cancelled" and recovered else "X1"
    assert text.index("**R2**") < text.index("**R3**") < text.index(f"**{marker}**")
    if kind == "silent":
        assert "**X1** · 00:05" in text
    if kind == "cancelled" and recovered:
        assert (
            "**C1** · 00:12 · Person stopped the AI's reply to M1 after 10 s; "
            "before the stop it saved R2, R3" in text
        )
    else:
        closing = "a later AI turn completed" if recovered else "no later AI turn completed"
        assert f"; before that it saved R2, R3; {closing})" in text
