import json

from app.providers.registry import invalidate_tenant_provider_cache
from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import session_repository
from app.repositories.store import store
from workspace_turn_helpers import (
    _artifact,
    _patch_arguments,
    _post_message,
    _session,
)


def test_assistant_turn_applies_change_and_replays_completed_turn(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    artifact = _artifact(session_id)
    initial_revision_id = artifact["latest_revision_id"]
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Add a concise closing sentence to the kickoff email.",
    )

    completion_count = 0

    def assistant_completion(**kwargs):
        nonlocal completion_count
        completion_count += 1
        return {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_prepare_1",
                                "type": "function",
                                "function": {
                                    "name": "patch",
                                    "arguments": json.dumps(
                                        _patch_arguments(
                                            artifact,
                                            "Before\n\nThank you.",
                                            summary="Add kickoff email closing",
                                            rationale=(
                                                "The candidate requested a concise closing sentence."
                                            ),
                                        )
                                    ),
                                },
                            }
                        ],
                    }
                }
            ],
            "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
        }

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        assistant_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 201
    payload = response.json()
    assert payload["kind"] == "change_set"
    assert payload["changeset"]["status"] == "applied"
    assert payload["changeset"]["summary"] == "Add kickoff email closing"
    assert workspace_service.get_artifact(artifact["artifact_id"])["latest_revision_id"] != initial_revision_id
    assert len(workspace_service.list_artifacts(session_id)) == 1

    retried = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    assert retried.status_code == 201
    assert retried.json() == payload
    assert completion_count == 1
    assert len(
        [
            event
            for event in session_repository.list_events(session_id)
            if event["event_type"] == "changeset_created"
        ]
    ) == 1

    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )
    assert conversation.status_code == 200
    conversation_items = conversation.json()["items"]
    assert [item["kind"] for item in conversation_items] == [
        "message",
        "assistant_turn",
        "change_set",
    ]
    assert conversation_items[1]["outcome"] == "completed"
    assert [(step["kind"], step.get("label")) for step in conversation_items[1]["steps"]] == [
        ("model", None),
        ("tool", "Proposed changes to kickoff_email.md"),
    ]
    assert conversation_items[2]["request_message_id"] == request_message_id

    events = [
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"]
        in {
            "assistant_turn_started",
            "assistant_changeset_prepare_requested",
            "assistant_changeset_prepare_completed",
            "assistant_turn_completed",
        }
    ]
    assert len(events) == 4
    turn_ids = {event["payload"]["assistant_turn_id"] for event in events}
    assert len(turn_ids) == 1
    assert {
        event["payload"].get("provider_tool_call_id")
        for event in events
        if event["event_type"] != "assistant_turn_started"
    } == {"call_prepare_1"}
    invocation_rows = list(store.candidate_workspace_tool_invocations.values())
    assert len(invocation_rows) == 1
    invocation = invocation_rows[0]
    assert invocation["tool_name"] == "patch"
    assert invocation["status"] == "completed"
    assert invocation["result"]["changeset_id"] == payload["changeset"][
        "changeset_id"
    ]
    prepare_events = [
        event
        for event in events
        if event["event_type"].startswith("assistant_changeset_prepare_")
    ]
    assert {
        event["payload"]["assistant_tool_invocation_id"]
        for event in prepare_events
    } == {invocation["invocation_id"]}
    assert {event["payload"]["tool_name"] for event in prepare_events} == {
        "patch"
    }


def test_non_opt_in_assistant_turn_persists_note_without_embedding_raw_event_content(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session(raw_content_opt_in=False)
    artifact = _artifact(session_id)
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Add a closing sentence to the kickoff email.",
    )
    provider_note = (
        "The remaining deliverable after session_submitted is the kickoff agenda."
    )
    expected_note = (
        "The remaining deliverable after the final submission is the kickoff agenda."
    )

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: {
            "choices": [
                {
                    "message": {
                        "content": provider_note,
                        "tool_calls": [
                            {
                                "id": "call_patch_with_note",
                                "type": "function",
                                "function": {
                                    "name": "patch",
                                    "arguments": json.dumps(
                                        _patch_arguments(
                                            artifact,
                                            "Before\n\nThank you.",
                                            summary="Add kickoff email closing",
                                            rationale="Candidate requested the edit.",
                                        )
                                    ),
                                },
                            }
                        ],
                    }
                }
            ]
        },
    )
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 201, response.text
    completed = next(
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "assistant_turn_completed"
    )
    assert "note" not in completed["payload"]
    persisted_changeset = store.candidate_workspace_change_sets[
        response.json()["changeset"]["changeset_id"]
    ]
    assert persisted_changeset["note"] == expected_note
    change_set_item = next(
        item for item in conversation.json()["items"] if item["kind"] == "change_set"
    )
    assert change_set_item["note"] == expected_note
    text_outcome = next(
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "assistant_message"
    )
    assert "reply" not in text_outcome["payload"]
