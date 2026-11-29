from uuid import UUID

from app.providers.registry import invalidate_tenant_provider_cache
from app.repositories.runtime import session_repository
from workspace_turn_helpers import (
    _post_message,
    _record_assistant_turn,
    _retry_turn_id,
    _session,
)


def test_assistant_turn_cancel_marks_retry_pre_start_turn(
    client,
    candidate_headers,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the kickoff note.",
    )
    failed_turn_id = "failed-turn-for-pre-start-retry-cancel"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=request_message_id,
        turn_id=failed_turn_id,
        terminal_event_type="assistant_turn_failed",
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
        headers=candidate_headers,
        json={
            "request_message_id": request_message_id,
            "retry_of_assistant_turn_id": failed_turn_id,
        },
    )

    retry_turn_id = _retry_turn_id(
        session_id,
        request_message_id,
        failed_turn_id,
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"turn_id": retry_turn_id, "status": "cancelled"}
    cancelled = [
        event
        for event in session_repository.list_events(UUID(session_id))
        if event["event_type"] == "assistant_turn_cancelled"
    ]
    assert len(cancelled) == 1
    assert cancelled[0]["payload"] == {
        "assistant_persona": "legacy",
        "assistant_turn_id": retry_turn_id,
        "request_message_id": request_message_id,
        "cancelled_at": cancelled[0]["payload"]["cancelled_at"],
        "stage": "pre_start",
        "retry_of_assistant_turn_id": failed_turn_id,
    }


def test_assistant_turn_retry_pre_start_cancel_is_idempotent(
    client,
    candidate_headers,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the kickoff note.",
    )
    failed_turn_id = "failed-turn-for-idempotent-retry-cancel"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=request_message_id,
        turn_id=failed_turn_id,
        terminal_event_type="assistant_turn_failed",
    )
    url = f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel"
    payload = {
        "request_message_id": request_message_id,
        "retry_of_assistant_turn_id": failed_turn_id,
    }

    first = client.post(url, headers=candidate_headers, json=payload)
    second = client.post(url, headers=candidate_headers, json=payload)

    retry_turn_id = _retry_turn_id(
        session_id,
        request_message_id,
        failed_turn_id,
    )
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json() == {
        "turn_id": retry_turn_id,
        "status": "cancelled",
    }
    assert sum(
        event["event_type"] == "assistant_turn_cancelled"
        for event in session_repository.list_events(UUID(session_id))
    ) == 1


def test_retry_pre_start_cancelled_turn_never_starts_or_calls_model(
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
    failed_turn_id = "failed-turn-for-cancelled-retry"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=request_message_id,
        turn_id=failed_turn_id,
        terminal_event_type="assistant_turn_failed",
    )
    retry_payload = {
        "request_message_id": request_message_id,
        "retry_of_assistant_turn_id": failed_turn_id,
    }
    cancel = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
        headers=candidate_headers,
        json=retry_payload,
    )
    completion_count = 0

    def completion(**_kwargs):
        nonlocal completion_count
        completion_count += 1
        return {"choices": [{"message": {"content": "Draft ready."}}]}

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        completion,
    )
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json=retry_payload,
    )

    assert cancel.status_code == 200, cancel.text
    assert response.status_code == 201, response.text
    assert response.json()["kind"] == "cancelled"
    assert response.json()["turn_id"] == cancel.json()["turn_id"]
    assert completion_count == 0
    events = session_repository.list_events(UUID(session_id))
    assert not any(
        event["event_type"] == "assistant_turn_started"
        and event["payload"].get("assistant_turn_id") == cancel.json()["turn_id"]
        for event in events
    )


def test_retry_pre_start_cancel_rejects_malformed_linked_terminal(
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
    failed_turn_id = "failed-turn-before-malformed-retry"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=request_message_id,
        turn_id=failed_turn_id,
        terminal_event_type="assistant_turn_failed",
    )
    retry_payload = {
        "request_message_id": request_message_id,
        "retry_of_assistant_turn_id": failed_turn_id,
    }
    cancel = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
        headers=candidate_headers,
        json=retry_payload,
    )
    retry_turn_id = cancel.json()["turn_id"]
    session_repository.append_events(
        UUID(session_id),
        [
            {
                "event_type": "assistant_turn_failed",
                "payload": {
                    "actor_type": "assistant",
                    "assistant_turn_id": retry_turn_id,
                    "request_message_id": request_message_id,
                    "error_code": "assistant_turn_provider_unavailable",
                },
            }
        ],
        producer="assistant",
    )
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("provider must not be called")
        ),
    )
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json=retry_payload,
    )

    assert cancel.status_code == 200, cancel.text
    assert response.status_code == 409
    assert response.json()["error_code"] == "assistant_turn_state_malformed"
