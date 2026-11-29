"""The packet parser against the synthetic sample packet (rating/sample)."""

import pytest

from aiw_scoring.rating_packet import blocks, parse_packet


@pytest.mark.parametrize("reference", ["M3", "P1", "the person's message"])
def test_failure_references_and_optional_header(reference):
    label = (
        f"AI did not reply to {reference} (the person stopped the turn after 10 s; "
        "no later AI turn completed)"
    )
    text = f"## Trace\n\n**X1** · 00:10 · {label}\n"
    data = parse_packet(text)
    assert data["ai_failures"] == []
    assert data["person_stops"] == []
    assert data["trace"][0]["answers"] == (
        None if reference == "the person's message" else reference
    )
    assert data["trace"][0]["label"] == label
    header = "AI turns that did not complete: 2 (X1, X2).\n\n"
    text = text.replace("## Trace\n\n", "## Trace\n\n" + header)
    text += (
        "\n**X2** · 00:11 · AI did not reply to M3 (turn failed after 1 s; "
        "no later AI turn completed)\n"
    )
    assert parse_packet(text)["ai_failures"] == ["X1", "X2"]


def test_headings_inside_fences_do_not_split_sections() -> None:
    text = "## Trace\n\n**M1** · 00:01 · Person message\n\n```text\n## not a heading\n```\n"
    kinds = [b["type"] for b in blocks(text)]
    assert kinds == ["line", "line", "line", "line", "fence"]
    data = parse_packet("| Session | `s` |\n| Task | 1 |\n\n" + text)
    assert data["trace"][0]["body"] == "## not a heading"


def test_missing_markers_attach_to_the_right_record() -> None:
    text = (
        "| Session | `s` |\n| Task | 2 |\n\n"
        "## Starting deliverables\n\n"
        "**R1** · Plan · starting template · `aaaa`\n\n```text\nplan\n```\n\n"
        "MISSING: session_started event is not in the trace.\n\n"
        "## Trace\n\n**M1** · 00:01 · Person message\n\n```text\nhi\n```\n\n"
        "## Final deliverables\n\n"
        "### Plan: Plan, final revision MISSING: final revision is not in the trace `bbbb`\n\n"
        "MISSING: final content is not in the snapshot.\n"
    )
    data = parse_packet(text)
    assert data["starting"][0]["body"] == "plan"
    assert data["header_notes"] == ["MISSING: session_started event is not in the trace."]
    assert data["trace"][0]["body"] == "hi" and data["trace"][0]["notes"] == []
    assert data["final"][0]["revision_id"].startswith("MISSING:")
    assert data["final"][0]["body"] == "MISSING: final content is not in the snapshot."


@pytest.mark.parametrize(
    ("prefix", "label", "kind", "actor", "answers", "wait", "saved", "recovered", "step"),
    [
        (
            "C1",
            "Person stopped the AI's reply to M3 after 44 s",
            "person_stop",
            "person",
            "M3",
            44,
            [],
            None,
            None,
        ),
        (
            "C2",
            "Person stopped the AI's reply to P1 after 4 min 20 s; before the stop it saved R4, R5",
            "person_stop",
            "person",
            "P1",
            260,
            ["R4", "R5"],
            None,
            None,
        ),
        (
            "C3",
            "Person stopped the AI's reply to the person's message after 62 min",
            "person_stop",
            "person",
            None,
            3720,
            [],
            None,
            None,
        ),
        (
            "X1",
            "AI did not reply to M3 (the person stopped the turn after 44 s; "
            "no later AI turn completed)",
            "ai_no_reply",
            "ai",
            "M3",
            44,
            [],
            False,
            None,
        ),
        (
            "X2",
            "AI did not reply to P1 (turn failed after 12 s; a later AI turn completed)",
            "ai_no_reply",
            "ai",
            "P1",
            12,
            [],
            True,
            None,
        ),
        (
            "X3",
            "AI did not reply to M3 (turn failed after 4 min 20 s; before that it saved R4, R5; "
            "no later AI turn completed)",
            "ai_no_reply",
            "ai",
            "M3",
            260,
            ["R4", "R5"],
            False,
            None,
        ),
        (
            "X4",
            "AI did not reply to M3 (no reply arrived; last recorded step: read requested; "
            "before that it saved R4; a later AI turn completed)",
            "ai_no_reply",
            "ai",
            "M3",
            None,
            ["R4"],
            True,
            "read requested",
        ),
        (
            "X5",
            "AI did not reply to the person's message (no reply arrived; "
            "last recorded step: turn started; no later AI turn completed)",
            "ai_no_reply",
            "ai",
            None,
            None,
            [],
            False,
            "turn started",
        ),
    ],
)
def test_typed_stop_and_no_reply_entries(
    prefix, label, kind, actor, answers, wait, saved, recovered, step
):
    data = parse_packet(f"## Trace\n\n**{prefix}** · 00:10 · {label}\n")
    entry = data["trace"][0]
    assert {
        key: entry[key] for key in ("kind", "actor", "answers", "wait_seconds", "saved", "label")
    } == {
        "kind": kind,
        "actor": actor,
        "answers": answers,
        "wait_seconds": wait,
        "saved": saved,
        "label": label,
    }
    if kind == "ai_no_reply":
        assert entry["recovered"] is recovered and entry["last_step"] == step
    else:
        assert "recovered" not in entry and "last_step" not in entry


def test_person_stops_header_with_multiple_ids():
    data = parse_packet("## Trace\n\nPerson stops followed by a later AI reply: 2 (C1, C2).\n")
    assert data["person_stops"] == ["C1", "C2"] and data["ai_failures"] == []
    assert data["legend"] == ""
