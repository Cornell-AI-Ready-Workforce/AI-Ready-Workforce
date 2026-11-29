import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
from uuid import UUID

import pytest

from app.providers.registry import invalidate_tenant_provider_cache
from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import session_repository
from app.repositories.store import store
from workspace_turn_helpers import (
    _artifact,
    _patch_arguments,
    _post_message,
    _record_assistant_turn,
    _session,
)


def test_assistant_turn_cancel_during_provider_call_discards_reply(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the kickoff note.",
    )
    provider_entered = Event()
    release_provider = Event()

    def blocking_completion(**_kwargs):
        provider_entered.set()
        assert release_provider.wait(timeout=5)
        return {"choices": [{"message": {"content": "Draft ready."}}]}

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        blocking_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")
    turn_url = f"/v1/sessions/{session_id}/workspace/assistant/turn"
    cancel_url = f"{turn_url}/cancel"

    with ThreadPoolExecutor(max_workers=1) as executor:
        turn_future = executor.submit(
            client.post,
            turn_url,
            headers=candidate_headers,
            json={"request_message_id": request_message_id},
        )
        assert provider_entered.wait(timeout=5)
        cancelled = client.post(
            cancel_url,
            headers=candidate_headers,
            json={"request_message_id": request_message_id},
        )
        release_provider.set()
        turn = turn_future.result(timeout=5)

    assert cancelled.status_code == 200, cancelled.text
    turn_id = cancelled.json()["turn_id"]
    assert turn.status_code == 201, turn.text
    assert turn.json() == {
        "kind": "cancelled",
        "turn_id": turn_id,
        "outcome": "cancelled",
    }
    events = session_repository.list_events(UUID(session_id))
    cancellation_events = [
        event
        for event in events
        if event["event_type"] == "assistant_turn_cancelled"
    ]
    assert len(cancellation_events) == 1
    assert cancellation_events[0]["payload"]["stage"] == "endpoint"
    assert not any(
        event["event_type"] == "assistant_turn_completed"
        for event in events
    )
    assert not [row for row in store.candidate_workspace_change_sets.values() if row["session_id"] == session_id]
    messages = workspace_service.list_messages(session_id)
    assert [message["role"] for message in messages] == ["candidate"]
    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )
    assert conversation.status_code == 200, conversation.text
    assert conversation.json()["active_turn"] is None
    assert [(item["kind"], item.get("outcome")) for item in conversation.json()["items"]] == [
        ("message", None),
        ("assistant_turn", "stopped"),
    ]


def test_assistant_turn_cancel_before_changeset_prepare_creates_no_changeset(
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
        "Revise the kickoff note.",
    )

    def cancelled_mutation_completion(**_kwargs):
        started = next(
            event
            for event in session_repository.list_events(UUID(session_id))
            if event["event_type"] == "assistant_turn_started"
        )
        turn_id = started["payload"]["assistant_turn_id"]
        session_repository.append_events(
            UUID(session_id),
            [
                {
                    "event_type": "assistant_turn_cancelled",
                    "producer_event_id": f"assistant-turn-cancelled:{turn_id}",
                    "payload": {
                        "assistant_turn_id": turn_id,
                        "request_message_id": request_message_id,
                        "cancelled_at": "2026-09-02T00:00:00+00:00",
                        "stage": "before_changeset_prepare",
                    },
                }
            ],
            producer="assistant",
        )
        return {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "cancelled_patch",
                                "type": "function",
                                "function": {
                                    "name": "patch",
                                    "arguments": json.dumps(
                                        _patch_arguments(
                                            artifact,
                                            "After",
                                            summary="Revise kickoff note",
                                            rationale="Candidate requested the revision.",
                                        )
                                    ),
                                },
                            }
                        ],
                    }
                }
            ]
        }

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        cancelled_mutation_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 201, response.text
    assert response.json()["outcome"] == "cancelled"
    assert not [row for row in store.candidate_workspace_change_sets.values() if row["session_id"] == session_id]
    events = session_repository.list_events(UUID(session_id))
    assert sum(
        event["event_type"] == "assistant_turn_cancelled"
        for event in events
    ) == 1
    assert not any(
        event["event_type"]
        in {
            "assistant_changeset_prepare_requested",
            "assistant_turn_completed",
            "changeset_created",
        }
        for event in events
    )


def test_cancelled_assistant_turn_is_terminal_and_not_retryable(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the kickoff note.",
    )
    turn_id = "turn-cancelled-terminal"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=request_message_id,
        turn_id=turn_id,
        terminal_event_type=None,
    )
    cancel = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    assert cancel.status_code == 200, cancel.text
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("provider must not be called")
        ),
    )
    invalidate_tenant_provider_cache("tenant_a")

    replay = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    retry = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={
            "request_message_id": request_message_id,
            "retry_of_assistant_turn_id": turn_id,
        },
    )

    assert replay.status_code == 201, replay.text
    assert replay.json() == {
        "kind": "cancelled",
        "turn_id": turn_id,
        "outcome": "cancelled",
    }
    assert retry.status_code == 409
    assert retry.json()["error_code"] == "assistant_turn_retry_cancelled"


@pytest.mark.parametrize("age_minutes", [0, 16])
def test_new_candidate_message_starts_after_cancelled_turn(
    client,
    candidate_headers,
    monkeypatch,
    age_minutes,
):
    session_id = _session()
    cancelled_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the kickoff note.",
    )
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=cancelled_message_id,
        turn_id="turn-cancelled-before-new-message",
        terminal_event_type=None,
        occurred_at=datetime.now(timezone.utc) - timedelta(minutes=age_minutes),
    )
    cancel = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
        headers=candidate_headers,
        json={"request_message_id": cancelled_message_id},
    )
    assert cancel.status_code == 200, cancel.text
    assert cancel.json()["status"] == "cancelled"
    cancelled = [
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "assistant_turn_cancelled"
    ]
    assert len(cancelled) == 1
    assert cancelled[0]["payload"]["assistant_turn_id"] == "turn-cancelled-before-new-message"
    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )
    assert conversation.status_code == 200, conversation.text
    assert conversation.json()["active_turn"] is None
    next_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Check the award terms.",
    )
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: {
            "choices": [{"message": {"content": "Check the award terms."}}]
        },
    )
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": next_message_id},
    )

    assert response.status_code == 201, response.text
    assert response.json()["kind"] == "assistant_message"
    assert response.json()["outcome"] == "completed"
