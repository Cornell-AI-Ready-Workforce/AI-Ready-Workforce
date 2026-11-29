import json
from uuid import UUID

from app.core.config import get_settings
from app.providers.registry import invalidate_tenant_provider_cache
from app.repositories.runtime import session_repository
from app.repositories.store import store
from workspace_turn_helpers import (
    _artifact,
    _post_message,
    _session,
    _write_arguments,
)


def test_changeset_turn_cancel_between_creation_and_completion_is_atomic(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    artifact = _artifact(session_id)
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the kickoff email.",
    )
    arguments = _write_arguments(
        artifact,
        "After",
        summary="Revise kickoff email",
        rationale="Candidate requested the edit.",
    )
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: {
            "choices": [
                {
                    "message": {
                        "content": "Draft ready.",
                        "tool_calls": [
                            {
                                "id": "call_write_atomic",
                                "type": "function",
                                "function": {
                                    "name": "write",
                                    "arguments": json.dumps(arguments),
                                },
                            }
                        ],
                    }
                }
            ]
        },
    )
    monkeypatch.setattr(get_settings(), "model_assistant", "gemini/gemini-3.7-flash")
    invalidate_tenant_provider_cache("tenant_a")

    real_complete = store.complete_candidate_workspace_changeset_tool_invocation
    injected = {"done": False}

    def injecting_complete(**kwargs):
        # Simulate a cancel that lands between Change Set creation and the
        # turn's completion: write the marker, then delegate to the real
        # persistence path. An atomic creation+completion must roll the whole
        # Change Set back (cancelled, no Change Set), never leave an orphan.
        if not injected["done"]:
            injected["done"] = True
            invocation_row = kwargs["invocation_row"]
            turn_id = invocation_row["assistant_turn_id"]
            session_repository.append_events(
                UUID(session_id),
                [
                    {
                        "event_type": "assistant_turn_cancelled",
                        "producer_event_id": f"assistant-turn-cancelled:{turn_id}",
                        "payload": {
                            "assistant_turn_id": turn_id,
                            "request_message_id": invocation_row[
                                "request_message_id"
                            ],
                            "cancelled_at": "2026-09-02T00:00:00+00:00",
                            "stage": "before_reply_persist",
                        },
                    }
                ],
                producer="assistant",
            )
        return real_complete(**kwargs)

    monkeypatch.setattr(
        store,
        "complete_candidate_workspace_changeset_tool_invocation",
        injecting_complete,
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 201, response.text
    assert response.json()["outcome"] == "cancelled"

    events = session_repository.list_events(UUID(session_id))
    assert not any(
        event["event_type"] == "assistant_turn_completed" for event in events
    )
    assert not any(
        event["event_type"] == "changeset_created" for event in events
    )
    assert (
        sum(
            event["event_type"] == "assistant_turn_cancelled" for event in events
        )
        == 1
    )
    pending = [
        changeset
        for changeset in store.candidate_workspace_change_sets.values()
        if changeset["session_id"] == session_id
    ]
    assert pending == []

    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )
    assert conversation.status_code == 200, conversation.text
    kinds = [(item["kind"], item.get("outcome")) for item in conversation.json()["items"]]
    assert kinds == [("message", None), ("assistant_turn", "stopped")]
