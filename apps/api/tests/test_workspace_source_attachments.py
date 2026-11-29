"""Sources attached to chat messages (L346, L531): validation, round trip and the attach event."""

from __future__ import annotations

import pytest

from app.core.security import issue_access_token
from app.repositories.runtime import session_repository
from app.services.candidate_workspace import workspace_service
from app.services.org_directory import ensure_organization
from workspace_turn_helpers import _source_pack_session


def _sources(seeded: list[dict]) -> list[str]:
    return [artifact["artifact_id"] for artifact in seeded if artifact["status"] == "source"]


def _post(client, headers, session_id, body="Use these.", **payload):
    return client.post(f"/v1/sessions/{session_id}/workspace/messages", headers=headers, json={"body": body, **payload})


def _attach_events(session_id: str) -> list[dict]:
    return [event["payload"] for event in session_repository.list_events(session_id)
            if event["event_type"] == "workspace_source_attached"]


@pytest.mark.parametrize("case", ["output", "other_session", "duplicate", "unknown"])
def test_post_message_refuses_an_attachment_that_is_not_a_source_of_this_session(client, candidate_headers, case):
    session_id, seeded = _source_pack_session(["Alpha source."])
    source = _sources(seeded)[0]
    output = next(artifact["artifact_id"] for artifact in workspace_service.list_artifacts(session_id)
                  if artifact["status"] != "source")
    other_source = _sources(_source_pack_session(["Other session source."])[1])[0]
    ids = {"output": [output], "other_session": [other_source], "duplicate": [source, source],
           "unknown": ["missing-artifact"]}[case]

    response = _post(client, candidate_headers, session_id, attached_artifact_ids=ids)

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "workspace_attachment_not_source"
    assert workspace_service.list_messages(session_id) == []
    assert _attach_events(session_id) == []


def test_post_message_refuses_client_metadata_that_sets_attachments(client, candidate_headers):
    session_id, seeded = _source_pack_session(["Alpha source."])

    response = _post(client, candidate_headers, session_id, metadata={"attached_artifact_ids": _sources(seeded)})

    assert response.status_code == 422, response.text
    assert workspace_service.list_messages(session_id) == []


def test_attached_ids_round_trip_and_reattach_records_one_event_per_id(client, candidate_headers):
    session_id, seeded = _source_pack_session(["Alpha source.", "Beta source."])
    first, second = _sources(seeded)

    created = _post(client, candidate_headers, session_id, "Private request text 4411.", attached_artifact_ids=[first])
    again = _post(client, candidate_headers, session_id, attached_artifact_ids=[first, second])
    plain = _post(client, candidate_headers, session_id, "No files this time.")

    assert [created.status_code, again.status_code, plain.status_code] == [201, 201, 201]
    assert created.json()["attached_artifact_ids"] == [first]
    assert "attached_artifact_ids" not in created.json()["metadata"]
    assert plain.json()["attached_artifact_ids"] == []
    listed = client.get(f"/v1/sessions/{session_id}/workspace/messages", headers=candidate_headers).json()["items"]
    assert [item["attached_artifact_ids"] for item in listed] == [[first], [first, second], []]
    conversation = client.get(f"/v1/sessions/{session_id}/workspace/conversation", headers=candidate_headers)
    assert [item["message"]["attached_artifact_ids"] for item in conversation.json()["items"]
            if item["kind"] == "message"] == [[first], [first, second], []]
    created_id, again_id = created.json()["message_id"], again.json()["message_id"]
    assert _attach_events(session_id) == [
        {"artifact_id": first, "message_id": created_id, "reattached": False},
        {"artifact_id": first, "message_id": again_id, "reattached": True},
        {"artifact_id": second, "message_id": again_id, "reattached": False},
    ]


def test_a_failed_attach_event_write_leaves_neither_the_message_nor_any_event(monkeypatch):
    from app.repositories.store import store
    from app.schemas.workspace import CandidateWorkspaceMessageCreate
    from app.services.workspace_source_attachments import post_candidate_message

    session_id, seeded = _source_pack_session(["Alpha source."])
    write_events = store._append_candidate_workspace_tool_events

    def fail_attach_events(db, **kwargs):
        if any(event.event_type == "workspace_source_attached" for event in kwargs["events"]):
            raise RuntimeError("event write failed")
        return write_events(db, **kwargs)

    monkeypatch.setattr(store, "_append_candidate_workspace_tool_events", fail_attach_events)
    payload = CandidateWorkspaceMessageCreate(body="Use this.", attached_artifact_ids=_sources(seeded))

    with pytest.raises(RuntimeError, match="event write failed"):
        post_candidate_message(session_id=session_id, payload=payload, created_by_subject="candidate_1")

    assert workspace_service.list_messages(session_id) == []
    assert not [event for event in session_repository.list_events(session_id)
                if event["event_type"] in {"workspace_message_appended", "workspace_source_attached"}]


def test_post_message_reads_no_artifact_content(client, candidate_headers, monkeypatch):
    from app.repositories.store import store

    session_id, seeded = _source_pack_session(["Alpha source."])
    read_rows = store.candidate_workspace_artifacts.get_many
    row_reads = []

    def no_content(*_args, **_kwargs):
        raise AssertionError("a message post must not load artifact content")

    def tracked_rows(keys):
        row_reads.append(sorted(keys))
        return read_rows(keys)

    monkeypatch.setattr(workspace_service, "list_artifacts", no_content)
    monkeypatch.setattr(store.candidate_workspace_artifacts, "get_many", tracked_rows)

    plain = _post(client, candidate_headers, session_id, "No files.")
    attached = _post(client, candidate_headers, session_id, attached_artifact_ids=_sources(seeded))

    assert [plain.status_code, attached.status_code] == [201, 201], attached.text
    assert row_reads == [_sources(seeded)]


def test_free_text_question_answer_carries_attachments_and_a_replay_records_no_new_event(client, candidate_headers):
    session_id, seeded = _source_pack_session(["Alpha source."])
    question = workspace_service.append_message(
        session_id=session_id, role="assistant", body="Which file?", created_by_actor="ai_assistant",
        metadata={"interaction_type": "question", "question": {
            "prompt": "Which file?", "options": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
            "allow_free_text": True}})
    answer = {"metadata": {"interaction_type": "question_answer", "question_message_id": question["message_id"],
                           "selected_option_id": None, "free_text": "Use the attached file."},
              "attached_artifact_ids": _sources(seeded)}

    created = _post(client, candidate_headers, session_id, "Use the attached file.", **answer)
    replay = _post(client, candidate_headers, session_id, "Use the attached file.", **answer)

    assert created.status_code == 201, created.text
    assert replay.json()["message_id"] == created.json()["message_id"]
    assert replay.json()["attached_artifact_ids"] == _sources(seeded)
    assert len(_attach_events(session_id)) == 1


def test_another_tenant_cannot_attach_to_this_session(client):
    session_id, seeded = _source_pack_session(["Alpha source."])
    ensure_organization("tenant_b")
    token = issue_access_token(role="candidate", user_id="candidate_1", tenant_id="tenant_b").access_token

    response = _post(client, {"Authorization": f"Bearer {token}"}, session_id, attached_artifact_ids=_sources(seeded))

    assert response.status_code == 404, response.text
    assert workspace_service.list_messages(session_id) == []
    assert _attach_events(session_id) == []
