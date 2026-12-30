"""The order of requests and AI revisions in feedback chat."""

import json
from types import SimpleNamespace

import pytest

from app.services import feedback_chat, steps_chat
from steps_chat_bundle import steps_chat_bundle, steps_chat_record
from steps_unit import compiled, demo_unit
from test_steps_packet_readback import protected_unit


def chat_input(monkeypatch, records, resolved, evidence, *, sections=()):
    monkeypatch.setattr(steps_chat, "steps_packet_inputs", lambda **kw: (records, None))
    monkeypatch.setattr(steps_chat, "resolve_session_binding", lambda _: resolved)
    monkeypatch.setattr(steps_chat, "unit_wording", lambda _: None)
    monkeypatch.setattr(steps_chat, "cards_evidence", lambda *_: evidence)
    monkeypatch.setattr(steps_chat, "_final_files", lambda items, _: items)
    served = ({}, {"debrief": {"fluency_sections": sections, "overall_score_out_of_5": 2}})
    score = SimpleNamespace(scorer_version="fixture", task_family_version="fixture")
    record = steps_chat.steps_chat_record(score, tenant_id="tenant_a", session_id="s", served=served)
    prompt = feedback_chat.build_chat_prompt("", record, [])
    return record, json.loads(prompt.split("## Evidence\n")[1].split("\n## Task")[0])


def test_chat_and_tip_readers_exclude_the_tasks_open_choices_from_new_content(monkeypatch):
    resolved = compiled(demo_unit())
    records = SimpleNamespace(sessions=[dict(id="s", instrument_snapshot={})], workspace_messages=[],
                              events=[], artifact_revisions=[])
    card = dict(key="description", score_out_of_5=3, did_well=[], improve=[dict(line_id="des_3")])
    record, data = chat_input(monkeypatch, records, resolved, steps_chat_bundle(), sections=[card])
    tips = steps_chat.feedback_reader_input(record["feedback_bundle"], reader="tips")
    choices = resolved.facts[1]["open_choices"]
    assert choices
    for reader in (data, tips):
        [move] = reader["moves"]
        assert move["move_id"] == "des_3" and not move["made"]
        assert move["credit_conditions"]["excluded_decisions"] == [
            {"name": item["name"], "principal_part": item["principal_part"]} for item in choices
        ]


def test_chat_and_tip_checks_use_protected_sources_from_the_bound_overlay(monkeypatch):
    resolved, _, title, _ = protected_unit()
    records = SimpleNamespace(sessions=[dict(id="s", instrument_snapshot={})], workspace_messages=[],
                              events=[], artifact_revisions=[])
    evidence = steps_chat_bundle()
    evidence["sources"].append({**evidence["sources"][0], "title": title.removeprefix("sources/"),
                                "source_id": "restricted"})
    record, data = chat_input(monkeypatch, records, resolved, evidence)
    tips = steps_chat.feedback_reader_input(record["feedback_bundle"], reader="tips")
    for reader in (data, tips):
        assert [s["source_id"] for s in reader["sources"] if s.get("must_not_share_with_ai")] == ["restricted"]
        assert reader["moves"] == []


@pytest.mark.parametrize(("first", "window", "files"), [
    (None, "setup", []),
    ("unsubmitted", "later", []),
    ("linked-plan", "later", ["plan"]),
    ("linked-email", "later", ["email"]),
])
def test_steps_chat_times_messages_by_file_in_stream_order(monkeypatch, first, window, files):
    # A chat reply, a manual save and a failed turn precede the first possible AI revision.
    revisions = [{"artifact_id": first, "revision_id": "r1"}] if first else []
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
        ("changeset_applied", {"revisions": [
            {"artifact_id": "linked-plan", "revision_id": "r2"},
            {"artifact_id": "linked-email", "revision_id": "r3"},
        ]}),
        ("workspace_message_appended", {"message_id": "c4"}),
        ("session_submitted", {}),
        ("workspace_message_appended", {"message_id": "late"}),
    ]
    at = "2026-10-01T12:00:00+00:00"
    rows = [dict(event_type=kind, payload=payload, stream_position=i, occurred_at=at)
            for i, (kind, payload) in enumerate(events)]
    messages = [dict(message_id=key, role="assistant" if key == "a1" else "candidate", seq=i, created_at=at,
                     body=key, metadata={"interaction_type": "starting_suggestion"} if key == "start" else {})
                for i, key in enumerate(("c1", "a1", "c2", "start", "c3", "c4", "late", "unplaced"))]
    records = SimpleNamespace(sessions=[dict(id="s", instrument_snapshot={})], workspace_messages=messages,
                              events=rows[::-1], artifact_revisions=[])
    record, data = chat_input(monkeypatch, records, compiled(demo_unit()), steps_chat_bundle())
    assert [(row["message_id"], row.get("window"), row.get("ai_changed_files")) for row in data["messages"]] == [
        ("c1", "setup", []), ("a1", None, None), ("c2", "setup", []), ("c3", window, files),
        ("c4", "later", ["email", "plan"]), ("late", None, None), ("unplaced", None, None),
    ]
    assert all("ai_changed_files" not in row for row in record["feedback_bundle"]["messages"])


def test_missing_artifact_identity_cannot_establish_a_file_order():
    events = [{"event_type": "changeset_applied", "payload": {"revisions": [{"revision_id": "r1"}]}}]
    with pytest.raises(ValueError, match="feedback_chat_steps_changeset_invalid"):
        steps_chat._prompt_windows([], events, steps_chat_bundle()["final_files"])


def test_chat_tags_person_messages_from_the_event_stream():
    record = steps_chat_record()
    record["feedback_bundle"]["messages"] = [
        dict(message_id="platform-reply", role="assistant", body="Synthetic platform reply."),
        dict(message_id="c1", role="candidate", body="Synthetic answer.", answers="platform-reply"),
        dict(message_id="a1", role="assistant", body="Synthetic AI output."),
        dict(message_id="c2", role="candidate", body="Synthetic later request."),
        dict(message_id="unlisted", role="candidate", body="Synthetic unlisted message."),
    ]
    record["message_windows"]["c2"] = {"ai_changed_files": ["email"], "window": "later"}
    prompt = feedback_chat.build_chat_prompt("SERVED_TEXT", record, [])
    data = json.loads(prompt.split("## Evidence\n")[1].split("\n## Task")[0])
    assert [(row["message_id"], row.get("window")) for row in data["messages"]] == [
        ("platform-reply", None), ("c1", "setup"), ("a1", None), ("c2", "later"), ("unlisted", None)]
    assert data["messages"][1]["answers"] == "platform-reply"
    assert data["messages"][3]["ai_changed_files"] == ["email"]
    assert all("window" not in row for row in record["feedback_bundle"]["messages"])
