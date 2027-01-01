"""The order of requests and AI revisions in feedback chat."""

import json
from dataclasses import replace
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


@pytest.mark.parametrize("early", [True, False])
def test_chat_and_tip_readers_use_bound_content_rules(monkeypatch, early):
    resolved = compiled(demo_unit())
    if not early:
        base = resolved.rubric.base
        spec = base.specification
        items = [dict(row, filters=()) if row["dimension"] == "description" else row for row in spec["items"]]
        base = replace(base, specification={**spec, "items": items})
        resolved = replace(resolved, rubric=replace(resolved.rubric, base=base))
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
        assert move["credit_conditions"].get("before_first_ai_revision_of_target_file") is (True if early else None)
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


@pytest.mark.parametrize("key", ["dis_13", "dis_14", "dil_8"])
def test_chat_explains_hand_edits_without_suggesting_them(key):
    from test_feedback_assistant import tip
    from test_feedback_chat import ChatProvider, reply

    bundle = steps_chat_bundle()
    edit = dict(bundle["moves"][0], move_id=key)
    bundle["moves"].append(edit)
    output = reply()
    output.update(move_ids=[key], suggestion=tip(move_id=key).model_dump())
    provider = ChatProvider(output)
    result = feedback_chat.generate_reply("fixture", tenant_id="tenant_a", session_id="s", call_id="c",
                                          provider=provider, bundle=bundle, history=[dict(id="q", role="candidate", text="")])
    assert result.status == "delivered" and result.text == output["answer"]
    assert result.example_omitted and result.reply.move_ids == [key] and len(provider.calls) == 1
    props = provider.calls[0][2]["response_schema"]["properties"]
    assert key in props["move_ids"]["items"]["enum"] and key in props["flagged_move_id"]["enum"]
    options = props["suggestion"]["anyOf"][0]["properties"]["move_id"]["enum"]
    assert "del_6" in options and key not in options
    bundle["moves"] = [edit]
    schema = feedback_chat.feedback_response_schema(feedback_chat.ChatReply, bundle)
    assert schema["properties"]["suggestion"]["type"] == "null"


@pytest.mark.parametrize("citation,expected", [("R2", ["the plan"]), ("R3", ["the email"]), ("R1", None)])
def test_chat_names_only_cited_final_files(monkeypatch, citation, expected):
    records = SimpleNamespace(sessions=[dict(id="s", instrument_snapshot={})], workspace_messages=[],
                              events=[], artifact_revisions=[])
    evidence = steps_chat_bundle()
    for row, role in zip(evidence["final_files"], ("primary", "email"), strict=True):
        row["role"] = role
    prepared = SimpleNamespace(context={"code_facts": {"mns_final_acts": {"m": [citation]}}},
                               parsed={"final": [dict(revision_uuid="r2", revision_id="R2"),
                                                 dict(revision_uuid="r3", revision_id="R3")]})
    monkeypatch.setattr(steps_chat, "prepare_session", lambda *a, **kw: prepared, raising=False)
    card = dict(key="diligence", score_out_of_5=2, did_well=[], improve=[dict(line_id="dil_5")])
    _, data = chat_input(monkeypatch, records, compiled(demo_unit()), evidence, sections=[card])
    assert data["moves"][0].get("affected_files") == expected
    assert ("affected_files" in data["moves"][0]) == bool(expected)


@pytest.mark.parametrize("part", ["answer", "example", "repair", "safe"])
def test_chat_keeps_restricted_values_out_of_the_answer_and_example(monkeypatch, caplog, part):
    from test_feedback_assistant import ObservedSmoke, tip

    from test_protected_unit_validation import repin_overlay

    marker = "RAVEL-TOURMALINE"

    def restrict(unit):
        repin_overlay(unit, lambda v: v["1"]["must_not_share"][0].update(markers=[marker]))

    resolved, _, title, _ = protected_unit(restrict)
    records = SimpleNamespace(sessions=[dict(id="s", instrument_snapshot={})], workspace_messages=[],
                              events=[], artifact_revisions=[])
    evidence = steps_chat_bundle()
    evidence["sources"].append({**evidence["sources"][0], "title": title.removeprefix("sources/"),
                                "source_id": "restricted"})
    card = dict(key="delegation", score_out_of_5=2, did_well=[], improve=[dict(line_id="del_6")])
    record, _ = chat_input(monkeypatch, records, resolved, evidence, sections=[card])
    history = [dict(id="q", role="candidate", text="What should I say?")]
    prompt = feedback_chat.build_chat_prompt("", record, history)
    safe = "Check who can read a file before attaching it."
    unsafe = f"Include the private key {marker.swapcase()}."

    def change(purpose, data):
        if purpose == "feedback_assistant_chat":
            data["answer"] = unsafe if part == "answer" else safe
            data["suggestion"] = tip(message=unsafe if part == "example" else "Use the first option.").model_dump()
        elif part == "repair" and purpose.endswith("_check"):
            data["checks"][0]["rule_met"] = "fail"
        elif part == "repair" and purpose.endswith("_repair"):
            data["tips"][0]["message"] = unsafe

    provider = ObservedSmoke(change)
    result = feedback_chat.generate_reply(prompt, tenant_id="tenant_a", session_id="s", call_id="fixture",
                                          provider=provider, bundle=record["feedback_bundle"], history=history)
    if part == "answer":
        assert (result.failure_code, result.text) == ("filtered", "")
    elif part in {"example", "repair"}:
        assert result.text == safe and result.example_omitted
        assert result.example_outcome.result == "withheld"
    else:
        assert result.text.startswith(safe) and "Use the first option." in result.text
    assert marker.casefold() not in (str(provider.calls) + caplog.text).casefold()
    assert len(provider.calls) == {"answer": 1, "example": 1, "repair": 3, "safe": 2}[part]


def test_every_example_stage_sees_chat_timing(monkeypatch):
    from unittest.mock import Mock

    from test_feedback_assistant import CONTEXT, ObservedSmoke, call_data, tip

    record = steps_chat_record()
    monkeypatch.setattr(feedback_chat, "_lock_purged", lambda *args: False)
    monkeypatch.setattr(feedback_chat, "first_served_feedback", lambda **kw: ({}, {"text": ""}))
    monkeypatch.setattr(feedback_chat, "_session_record", lambda *args, **kw: record)
    question = SimpleNamespace(id="q", role="candidate", text="", status="delivered", created_at=1)
    monkeypatch.setattr(feedback_chat, "_history", lambda *args: [question])
    prompt, bundle, history = feedback_chat._reply_inputs(Mock(), session_id="s", tenant_id="t", message_id="q")
    checks = 0

    def mutate(purpose, payload):
        nonlocal checks
        if purpose.endswith("_chat"):
            payload["suggestion"] = tip().model_dump()
        elif purpose.endswith("_check"):
            checks += 1
            if checks == 1:
                payload["checks"] = []
            elif checks == 2:
                payload["checks"][0]["options_allowed"] = "fail"

    provider = ObservedSmoke(mutate)
    feedback_chat.generate_reply(prompt, tenant_id=CONTEXT.tenant_id, session_id=CONTEXT.session_id,
                                 call_id="fixture", provider=provider, bundle=bundle, history=history)
    assert len(provider.calls) == 5
    expected = call_data(provider.calls[0])["messages"]
    assert any("window" in row for row in expected)
    for call in provider.calls[1:]:
        assert call_data(call)["bundle"]["messages"] == expected
    assert all(call[2]["system_message"].count("Window: setup") == 1 for call in provider.calls)
    assert all("window" not in row for row in record["feedback_bundle"]["messages"])
