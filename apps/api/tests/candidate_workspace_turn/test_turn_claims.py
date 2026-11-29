import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
from uuid import UUID

from app.providers.registry import invalidate_tenant_provider_cache
from app.repositories.runtime import session_repository
from app.repositories.store import store
from workspace_turn_helpers import (
    _artifact,
    _patch_arguments,
    _post_message,
    _record_assistant_turn,
    _session,
)


def test_assistant_turn_rejects_cross_session_message_before_provider_call(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    other_session_id = _session()
    other_message_id = _post_message(
        client,
        candidate_headers,
        other_session_id,
        "Revise the memo.",
    )

    def fail_completion(**kwargs):
        raise AssertionError("provider must not be called")

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        fail_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": other_message_id},
    )

    assert response.status_code == 404
    assert response.json()["error_code"] == "request_message_not_found"
    assert session_repository.list_events(session_id) == []


def test_assistant_turn_applies_first_of_multiple_provider_tool_calls(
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
    arguments = json.dumps(
        _patch_arguments(
            artifact,
            "After",
            summary="Revise email",
            rationale="Requested revision.",
        )
    )
    second_arguments = json.dumps(
        _patch_arguments(
            artifact,
            "Second",
            summary="Second revision",
            rationale="Should be dropped.",
        )
    )

    def two_call_completion(**kwargs):
        return {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "patch",
                                    "arguments": arguments,
                                },
                            },
                            {
                                "id": "call_2",
                                "type": "function",
                                "function": {
                                    "name": "patch",
                                    "arguments": second_arguments,
                                },
                            },
                        ],
                    }
                }
            ]
        }

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        two_call_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 201, response.text
    assert response.json()["kind"] == "change_set"
    pending = next(row for row in store.candidate_workspace_change_sets.values() if row["session_id"] == session_id)
    assert pending is not None
    assert pending["summary"] == "Revise email"
    assert "Second" not in json.dumps(pending)
    assert "provider_litellm_workspace_tool_count_invalid" not in str(response.json())


def test_assistant_turn_reports_durable_started_event_as_retryable_in_progress(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the kickoff email.",
    )
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_turn_started",
                "payload": {
                    "actor_type": "ai_assistant",
                    "assistant_turn_id": "turn_interrupted",
                    "request_message_id": request_message_id,
                    "candidate_id": "candidate_1",
                },
            }
        ],
        producer="assistant",
    )

    def fail_completion(**kwargs):
        raise AssertionError("provider must not be reinvoked")

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        fail_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")

    first = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    second = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert first.status_code == second.status_code == 409
    assert first.json()["error_code"] == "assistant_turn_in_progress"
    failures = [
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "assistant_turn_failed"
    ]
    assert failures == []


def test_assistant_turn_rejects_new_request_while_young_turn_is_active(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    active_request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Check the award terms.",
    )
    new_request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the kickoff note.",
    )
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=active_request_message_id,
        turn_id="turn-active-young",
        terminal_event_type=None,
    )
    before_events = session_repository.list_events(UUID(session_id))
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
        json={"request_message_id": new_request_message_id},
    )

    assert response.status_code == 409
    assert response.json()["error_code"] == "assistant_turn_in_progress"
    assert session_repository.list_events(UUID(session_id)) == before_events


def test_assistant_turn_heals_old_orphan_before_starting_new_request(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    orphaned_request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Check the award terms.",
    )
    new_request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the kickoff note.",
    )
    frozen_now = datetime(2026, 8, 25, 15, 0, tzinfo=timezone.utc)
    orphaned_turn_id = "turn-active-orphaned"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=orphaned_request_message_id,
        turn_id=orphaned_turn_id,
        terminal_event_type=None,
        occurred_at=frozen_now - timedelta(minutes=16),
    )
    monkeypatch.setattr(
        "app.services.candidate_workspace_turn.lifecycle._now_utc",
        lambda: frozen_now,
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

    with ThreadPoolExecutor(max_workers=1) as executor:
        turn_future = executor.submit(
            client.post,
            f"/v1/sessions/{session_id}/workspace/assistant/turn",
            headers=candidate_headers,
            json={"request_message_id": new_request_message_id},
        )
        assert provider_entered.wait(timeout=5)
        conversation = client.get(
            f"/v1/sessions/{session_id}/workspace/conversation",
            headers=candidate_headers,
        )
        release_provider.set()
        turn_response = turn_future.result(timeout=5)

    assert conversation.status_code == 200, conversation.text
    orphaned_failure = next(
        item
        for item in conversation.json()["items"]
        if item["kind"] == "assistant_failure"
    )
    assert orphaned_failure["request_message_id"] == orphaned_request_message_id
    assert orphaned_failure["assistant_turn_id"] == orphaned_turn_id
    assert orphaned_failure["error_code"] == "assistant_turn_orphaned"
    assert orphaned_failure["can_retry"] is True
    assert conversation.json()["active_turn"]["request_message_id"] == (
        new_request_message_id
    )
    assert conversation.json()["active_turn"]["assistant_turn_id"] != (
        orphaned_turn_id
    )
    assert turn_response.status_code == 201, turn_response.text
