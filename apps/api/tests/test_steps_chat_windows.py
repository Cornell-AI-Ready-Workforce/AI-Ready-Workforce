"""Feedback and scoring use the same boundary for a person's first draft."""

import json
from types import SimpleNamespace

import pytest

from app.services import feedback_chat, steps_chat
from app.services.steps_chat_prompt import STEPS_CHAT_PROMPT
from steps_chat_bundle import steps_chat_bundle


@pytest.mark.parametrize("revisions,window", [([], "setup"), ([{"revision_id": "r1"}], "later")])
def test_steps_chat_times_messages_by_the_first_ai_file_revision(monkeypatch, revisions, window):
    # A chat reply, a manual save and a failed turn precede the first possible AI revision.
    events = [
        ("workspace_message_appended", {"message_id": "c1"}),
        ("workspace_message_appended", {"message_id": "a1"}),
        ("assistant_turn_completed", {"request_message_id": "c1"}),
        ("artifact_revision_saved", {"revision_id": "manual"}),
        ("workspace_message_appended", {"message_id": "c2"}),
        ("assistant_turn_failed", {}),
        ("workspace_message_appended", {"message_id": "start"}),
        ("changeset_applied", {"revisions": revisions}),
        ("workspace_message_appended", {"message_id": "c3"}),
        ("session_submitted", {}),
        ("workspace_message_appended", {"message_id": "late"}),
    ]
    at = "2026-10-01T12:00:00+00:00"
    rows = [dict(event_type=kind, payload=payload, stream_position=i, occurred_at=at)
            for i, (kind, payload) in enumerate(events)]
    messages = [dict(message_id=key, role="assistant" if key == "a1" else "candidate", seq=i, created_at=at,
                     body=key, metadata={"interaction_type": "starting_suggestion"} if key == "start" else {})
                for i, key in enumerate(("c1", "a1", "c2", "start", "c3", "late", "unplaced"))]
    records = SimpleNamespace(sessions=[dict(id="s", instrument_snapshot={})], workspace_messages=messages,
                              events=rows[::-1], artifact_revisions=[])
    monkeypatch.setattr(steps_chat, "steps_packet_inputs", lambda **kw: (records, None))
    monkeypatch.setattr(steps_chat, "resolve_session_binding", lambda _: SimpleNamespace(facts={1: {}}))
    monkeypatch.setattr(steps_chat, "unit_wording", lambda _: None)
    monkeypatch.setattr(steps_chat, "cards_evidence", lambda *_: dict(steps_chat_bundle(), final_files=[]))
    served = ({}, {"debrief": {"fluency_sections": [], "overall_score_out_of_5": 2}})
    score = SimpleNamespace(scorer_version="fixture", task_family_version="fixture")
    record = steps_chat.steps_chat_record(score, tenant_id="tenant_a", session_id="s", served=served)
    prompt = feedback_chat.build_chat_prompt("", record, [])
    assert "before the first AI file change" in STEPS_CHAT_PROMPT
    data = json.loads(prompt.split("## Evidence\n")[1].split("\n## Task")[0])
    assert [(row["message_id"], row.get("window")) for row in data["messages"]] == [
        ("c1", "setup"), ("a1", None), ("c2", "setup"), ("c3", window), ("late", None), ("unplaced", None)]
