"""The bounded session evidence that the steps_v1 feedback chat reads (L539).

These tests came from the retired moves_v1 test files; the helpers kept their code.
"""
import json

import pytest

from app.services.scoring import ScoringEvidenceOverflow
from app.services.session_evidence import bounded_evidence

TOOL_EVENTS = (
    "assistant_workspace_tool_requested", "assistant_changeset_prepare_requested",
    "assistant_changeset_prepared", "assistant_changeset_prepare_completed",
    "assistant_workspace_tool_completed", "assistant_turn_completed",
)


def size(value):
    return len(json.dumps(value, ensure_ascii=False, default=str).encode())


def shaped_session():
    messages = [{"message_id": "m0", "role": "candidate", "body": "Review the plan. " * 20}]
    revisions, operations, events = [], [], []
    for document, chars, operation_size in (("plan", 5358, 23942), ("email", 2391, 10024)):
        body = document[0] * chars + "\nVersion 0."
        revisions.append({"artifact_id": document, "revision_id": f"{document}-0", "created_by_actor": "assistant",
                          "content": body, "created_at": "2026-09-30T10:00:00Z"})
        operation = {"operation_type": "update_artifact", "target_artifact_id": document,
                     "base_revision_id": f"{document}--1", "summary": "Update the document.",
                     "after_preview": body, "operation_payload": {"content": body}}
        operation["operation_payload"]["padding"] = "x" * (operation_size - size(operation) - 15)
        operations.append(operation)
    for kind in TOOL_EVENTS:
        events.append({"event_type": kind, "actor": "assistant", "occurred_at": "2026-09-30T10:00:00Z",
                       "payload": {"provider_tool_call_id": "x" * 37000, "result_sha256": "opaque",
                                   "changeset_id": "cs0", "request_message_id": "m0"}})
    events.extend({"event_type": "workspace_artifact_opened", "actor": "candidate",
                   "occurred_at": "2026-09-30T10:29:00Z", "payload": {"artifact_id": "plan", "revision_id": "plan-0"}}
                  for _ in range(20))
    return dict(messages=messages, events=events, revisions=revisions,
                change_sets=[{"changeset_id": "cs0", "status": "applied", "created_by_actor": "assistant",
                              "operations": operations}],
                task_prompt="Plan the event.", final_response=revisions[-2]["content"] + revisions[-1]["content"],
                items=[])


def edited(before, after):
    inputs = shaped_session()
    inputs["revisions"] = [dict(revision_id="ai", artifact_id="p", created_by_actor="assistant", content=before),
                           dict(revision_id="edit", artifact_id="p", created_by_actor="candidate",
                                parent_revision_id="ai", content=after)]
    return bounded_evidence(**inputs)[2][-1]


def realistic_session(message_count, turns, saves):
    inputs = shaped_session()
    inputs["messages"] = [{"message_id": f"m{i}", "role": "candidate" if i % 2 == 0 else "assistant",
                           "body": (f"Request {i}: check the room, meals and agenda against the source. " * 40)[:2000]}
                          for i in range(message_count)]
    inputs["revisions"] = [{"artifact_id": f"source{i}", "revision_id": f"s{i}", "created_by_actor": "system",
                            "content": f"Source {i}: " + "Source facts. " * 220} for i in range(6)]
    inputs["events"], inputs["change_sets"] = [], []
    documents = {"plan": [f"Agenda block {i}: confirm the owner, room, timing, capacity and meal requirements before publishing."
                          for i in range(55)],
                 "email": [f"Email line {i}: confirm the final arrangements with the organizer and attendees." for i in range(30)]}
    parents = dict.fromkeys(documents)
    saves_left = saves
    for turn in range(turns):
        operations = []
        for document, lines in documents.items():
            for offset in range(len(lines) if (turn + 1) % 5 == 0 else max(1, round(len(lines) * .12))):
                index = (turn * 7 + offset) % len(lines)
                lines[index] = f"{document} draft {turn}, line {index}: confirm the revised agenda, room, meals, timing and owner with the organizer."
            body, revision_id = "\n".join(lines), f"{document}-{turn}"
            inputs["revisions"].append({"artifact_id": document, "revision_id": revision_id,
                "parent_revision_id": parents[document], "created_by_actor": "assistant", "content": body})
            parents[document] = revision_id
            operations.append({"operation_type": "update_artifact", "target_artifact_id": document,
                               "summary": "Revise the arrangements.", "operation_payload": {"content": body}})
        inputs["change_sets"].append({"changeset_id": f"cs{turn}", "status": "applied", "operations": operations})
        inputs["events"].append({"event_type": "changeset_applied", "actor": "candidate",
            "occurred_at": f"2026-09-30T10:{turn:02d}:00Z", "created_at": f"2026-09-30T10:{turn:02d}:00Z",
            "payload": {"changeset_id": f"cs{turn}"}})
        if saves_left and turn % 2 == 0:
            document = "plan" if saves_left % 2 else "email"
            documents[document].append(f"Candidate decision {saves_left}: keep the verified room and confirm the date.")
            inputs["revisions"].append({"artifact_id": document, "revision_id": f"save{saves_left}",
                "parent_revision_id": parents[document], "created_by_actor": "candidate",
                "content": "\n".join(documents[document])})
            parents[document] = f"save{saves_left}"
            saves_left -= 1
    assert saves_left == 0
    inputs.update(task_prompt="t" * 4000, items=[{"item_id": "reviewer", "decides": "d" * 4000}],
                  final_response="\n\n".join("\n".join(lines) for lines in documents.values()))
    return inputs


def test_realistic_sessions_keep_every_distinct_draft_and_fit():
    inputs = realistic_session(40, 20, 10)
    bounded = bounded_evidence(**inputs)
    sections = dict(zip(("messages", "events", "revisions", "change_sets"), bounded))
    assert size({**inputs, **sections}) < 512000
    texts = {r["revision_id"]: r["content"] for r in bounded[2] if "content" in r}
    for original, projected in zip(inputs["revisions"], bounded[2]):
        assert (projected["content"] if "content" in projected else texts[projected["content_ref"]]) == original["content"]
        assert "content_patch" not in projected
    assert all("created_at" not in event and "occurred_at" in event for event in bounded[1])


def test_provider_signatures_never_reach_bounded_evidence():
    encoded = json.dumps(bounded_evidence(**shaped_session()))
    assert "x" * 37000 not in encoded and "opaque" not in encoded


def test_repeated_revision_text_is_referenced_and_candidate_edit_preserved():
    inputs = shaped_session()
    original = inputs["revisions"][0]
    inputs["revisions"].append({**original, "revision_id": "candidate-edit", "created_by_actor": "candidate"})
    revisions = bounded_evidence(**inputs)[2]
    assert [row["added_lines"] for row in revisions if row["created_by_actor"] == "candidate"] == [original["content"]]
    assert sum("content" in r and r["content"] == original["content"] for r in revisions) == 1


@pytest.mark.parametrize("section", ["messages", "events", "revisions", "change_sets", "total"])
def test_overflow_detail_identifies_section_and_bytes(section):
    inputs = shaped_session()
    if section == "messages":
        inputs[section][0]["body"] = "private" * 80000
    elif section == "events":
        inputs[section] = [{"event_type": "assistant_message", "payload": {"reply": "private" * 80000}}]
    elif section == "revisions":
        inputs[section][0]["content"] = "private" * 80000
    elif section == "change_sets":
        inputs[section][0]["summary"] = "private" * 80000
    else:
        inputs["messages"][0]["body"] = "private" * 40000
        inputs["revisions"][0]["content"] = "private" * 40000
    with pytest.raises(ScoringEvidenceOverflow) as caught:
        bounded_evidence(**inputs)
    detail = json.loads(str(caught.value).split("evidence_window_overflow ", 1)[1])
    assert detail["section"] == section
    assert detail["size_bytes"] > detail["limit_bytes"] == 512000
    assert "private" not in str(caught.value)


@pytest.mark.parametrize("field", ["attached_quotes", "open_file"])
def test_message_context_counts_toward_byte_limit(field):
    inputs = shaped_session()
    inputs["messages"][0][field] = "private" * 80000
    with pytest.raises(ScoringEvidenceOverflow):
        bounded_evidence(**inputs)


@pytest.mark.parametrize("edit,expected", [
    ("Line 5 (AI): agenda block 5\nMy verified room is B.", "My verified room is B."),
    ("Line 5 (candidate): verified agenda block 5", "Line 5 (candidate): verified agenda block 5"),
    ("Line 5 (AI): agenda block 5", ""),
])
def test_candidate_revision_added_lines(edit, expected):
    assert edited("Line 5 (AI): agenda block 5", edit)["added_lines"] == expected


def test_restore_adds_no_candidate_lines():
    inputs = shaped_session()
    inputs["revisions"] = [
        {"revision_id": "ai", "artifact_id": "plan", "created_by_actor": "assistant", "content": "AI replacement"},
        {"revision_id": "restored", "artifact_id": "plan", "created_by_actor": "candidate",
         "creation_reason": "candidate_restore", "parent_revision_id": "ai", "content": "Earlier AI draft"},
    ]
    assert bounded_evidence(**inputs)[2][1]["added_lines"] == ""


def test_assistant_refresh_is_excluded_but_candidate_and_legacy_opens_remain():
    inputs = shaped_session()
    inputs["events"] = [{"event_type": "workspace_artifact_opened", "actor": "candidate",
                         "payload": {"artifact_id": "plan", **payload}}
                        for payload in ({}, {"trigger": "candidate"}, {"trigger": "assistant_update"})]
    events = bounded_evidence(**inputs)[1]
    assert len(events) == 2
    assert events[0] == events[1]


def test_one_word_edit_does_not_claim_untouched_ai_sentences():
    ai_line = "Working lunch is ordered for twelve ($19.50/person). This keeps the team focused and covers dietary needs."
    added = edited("Agenda\n" + ai_line + "\nClose", "Agenda\n" + ai_line.replace("lunch", "breakfast") + "\nClose")
    assert "Working breakfast" in added["added_lines"]
    assert "This keeps the team focused" not in added["added_lines"]


@pytest.mark.parametrize("before,after,added", [
    ("Room: Oak.\nRoom: Elm.\n", "Room: Elm.\nRoom: Elm.\n", "Room: Elm.\n"),
    ("Licence 2.\n", "Licence 2.\nLicence 2.\n", "Licence 2.\n"),
    ("Room: Oak. Booked.\nPending.\n", "Room: Oak. Pending.\nPending.\n", "Pending.\n"),
    ("First.\nMoved.\nLast.\n", "First.\nLast.\nMoved.\n", ""),
    ("Room: Oak. Booked for 19 people. Call Ann.\nX.\nY.\nZ.\n",
     "X.\nY.\nZ.\nRoom: Oak. Booked for 20 people. Call Ann.\n", "Booked for 20 people.\n"),
    ("Room: Oak. Booked.\nPending.\nX.\nY.\nZ.\n", "Room: Oak. Pending.\nX.\nY.\nZ.\nPending.\n", "Pending.\n"),
    ("Room: Oak. Booked.\nX.\nY.\nZ.\n", "Room: Oak. Pending.\nX.\nY.\nZ.\nRoom: Oak. Booked.\n", "Pending.\n"),
    ("Room: Oak. Booked.\nX.\nY.\nZ.\n",
     "Intro.\nRoom: Oak. Pending.\nX.\nY.\nZ.\nRoom: Oak. Booked.\n", "Intro.\nPending.\n"),
    ("Room: Oak. Booked.\nLunch: 19. Booked.\nX.\nY.\nZ.\n",
     "Lunch: 19. Pending.\nRoom: Oak. Pending.\nX.\nY.\nZ.\nRoom: Oak. Booked.\nLunch: 19. Booked.\n",
     "Pending.\nPending.\n"),
])
def test_added_text_consumes_only_removed_copies(before, after, added):
    assert edited(before, after)["added_lines"] == added


def test_large_replace_block_pairs_added_lines_by_position():
    original = "".join(f"Room: {index}. Booked.\n" for index in range(101))
    changed = "".join(f"Room: {(index + 1) % 101}. Pending.\n" for index in range(101))
    anchors = "".join(f"Anchor {index}.\n" for index in range(102))
    assert edited(original + anchors, changed + anchors + original)["added_lines"] == changed


@pytest.mark.parametrize("reply_truncated", [False, True])
def test_compiled_plan_operations_fit_and_chat_is_sent_once(reply_truncated):
    from app.content.document_compilation import compile_document_v1
    from app.content.formats import resolve_format

    plan = "# Recovery plan\n\n" + "\n\n".join(
        f"## Agenda item {index}\nOwner: Operations. Confirm the room, attendees, meal needs and schedule with the "
        "organizer before publishing." for index in range(10))
    before = compile_document_v1("# Plan\nDraft pending.", presentation_type="document", material_id="plan")
    after = compile_document_v1(plan, presentation_type="document", material_id="plan")
    preview = resolve_format(None, {"content": before}).preview_text
    # Read a historical change-set row; new document changes cannot be compiled.
    operation = {
        "operation_type": "update_artifact", "target_artifact_id": "plan", "target_artifact_type": "document",
        "base_revision_id": "r0", "operation_payload": {"content": after, "metadata": {"path": "plan.md"}},
        "before_preview": preview(before), "after_preview": preview(after), "summary": "Update plan.md",
    }
    body = "Review this plan. " * 4000
    messages = [{"message_id": "c1", "role": "candidate", "body": body},
                {"message_id": "a1", "role": "assistant", "body": "Plan prepared."}]
    events = [{"event_type": "workspace_message_appended", "payload": {"message_id": "c1", "body": body}},
              {"event_type": "assistant_message", "payload": {"request_message_id": "c1", "message": body,
                                                               "reply": "Plan" if reply_truncated else "Plan prepared.",
                                                               "reply_truncated": reply_truncated}}]
    bounded = bounded_evidence(messages, events, [{"revision_id": "r1", "content": after}],
                               [{"changeset_id": "cs1", "operations": [operation]}],
                               task_prompt="Plan a recovery day.", final_response=plan, items=[])
    _, clean_events, _, changes = bounded
    assert json.dumps(bounded).count("Plan prepared.") == 1
    assert "reply" not in clean_events[1]["payload"]
    assert "operation_payload" not in changes[0]["operations"][0]
    assert body not in json.dumps(clean_events)
