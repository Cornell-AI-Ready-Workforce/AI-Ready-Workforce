"""Live step_context rules: packet MISSING markers that context_ids cites, document titles of
opened and viewed acts, and the act kind of a rendered person or platform message.
Cases moved from the deleted steps version 2 to 4 tests."""

import pytest
from test_code_facts import event, synthetic

from aiw_scoring.packet_builder import _Packet
from aiw_scoring.packets import Trace, render_packet
from aiw_scoring.step_context import _document, ai_failure_context, context_ids

ENTRIES = "\n".join(f"**{act}** · entry" for act in ("M1", "M2", "M3", "A1", "R1")) + "\n"


@pytest.mark.parametrize(
    ("kind", "payload"),
    [
        ("context_added_to_chat", {"source_revision_id": "rev-2"}),
        (
            "workspace_deliverable_selection_changed",
            {
                "artifact_id": "abc-123",
                "artifact_revision_id": "rev-2",
                "deliverable_key": "memo",
            },
        ),
        (
            "changeset_applied",
            {
                "changeset_id": "change",
                "revisions": [
                    {"artifact_id": "abc-123", "revision_id": "rev-2"},
                    {"artifact_id": "budget", "revision_id": "rev-budget"},
                ],
            },
        ),
    ],
    ids=["added-to-chat", "chosen-deliverable", "ai-change"],
)
def test_missing_document_in_packet_entry(kind, payload):
    builder = _Packet(
        Trace(
            artifacts={"budget": {"title": "Budget table"}},
            revisions={"rev-2": {"artifact_id": "abc-123", "content": None}},
            changesets={"change": {"note": ""}},
        ),
        None,
    )
    builder.revision_ids["rev-2"] = "R2"
    builder.labels["memo"] = "Final memo"
    builder.counters["F"] = 2
    line = builder.entries({"event_type": kind, "payload": payload}, "01:00")[0]
    assert "MISSING: document abc-123" in context_ids(ENTRIES + line)


@pytest.mark.parametrize(
    ("marker", "ref", "valid"),
    [
        ("", "MISSING: event log", False),
        ("```text\nMISSING: event log\n```\n", "MISSING: event log", False),
        ("MISSING: event log extra\n", "MISSING: event log", False),
        ("MISSING: event log\n", "MISSING: event log", True),
        ("| Task brief | MISSING: brief title |\n", "MISSING: brief title", True),
        ("**R1** · MISSING: document abc · version 1 · `abc`\n", "MISSING: document abc", True),
        ("```text\nMISSING: brief objective\n```\n", "MISSING: brief objective", True),
        *[
            (f"MISSING: {what}\n", f"MISSING: {what}", True)
            for what in (
                "revision abc-123 is not earlier in the trace",
                "revision abc-123 is not in artifact_revisions",
                "revision abc-123 content was purged",
                "parent abc-123 content; diff from empty",
                "message abc-123 body",
                "changeset abc-123",
                "request email sources/Request email",
                "session_submitted event",
                "submission source None",
                "trace event for revision abc-123",
                "final deliverables in the submission event",
                "final revision abc-123 is not in the trace",
                "session record",
                "session_started event; times count from the first event",
                "context item abc-123 is not in workspace_context_items",
                "context item abc-123 quote was purged",
            )
        ],
    ],
)
def test_missing_ref_must_match_packet_marker(marker, ref, valid):
    assert (ref in context_ids(ENTRIES + marker)) is valid


@pytest.mark.parametrize("kind", ["opened", "viewed"])
@pytest.mark.parametrize("document", ["Plan (v2)", "Other"])
def test_opened_parenthetical_title_and_viewed_mode_are_distinct(kind, document):
    label = (
        f"Person {kind} {document}" + (" (preview)" if kind == "viewed" else "") + ", showing R1"
    )
    assert _document(dict(kind=kind, label=label)) == document


@pytest.mark.parametrize("platform", [False, True])
def test_packet_message_and_platform_prompt_routes(platform):
    trace = synthetic(event("workspace_message_appended", 25, message_id="person"))
    trace.messages["person"] = dict(
        role="candidate",
        body="Synthetic request.",
        metadata={
            "open_artifact_path": "Plan",
            "interaction_type": "starting_suggestion" if platform else "message",
        },
    )
    identifiers = {
        "ai-r1": "10000000-0000-4000-8000-000000000002",
        "ai-r2": "10000000-0000-4000-8000-000000000003",
    }

    def replace(value):
        if isinstance(value, dict):
            return {identifiers.get(k, k): replace(v) for k, v in value.items()}
        if isinstance(value, list):
            return [replace(v) for v in value]
        return identifiers.get(value, value) if isinstance(value, str) else value

    trace.events = replace(trace.events)
    trace.revisions = replace(trace.revisions)
    rendered, _ = render_packet(trace, "synthetic", 1, "Diligence", "synthetic", None)
    kinds = ai_failure_context(rendered)["act_kinds"]
    assert kinds.get("P1" if platform else "M1") == (
        "platform_prompt" if platform else "person_message"
    )
