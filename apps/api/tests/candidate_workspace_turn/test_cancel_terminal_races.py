from datetime import datetime, timedelta, timezone
from uuid import UUID

from app.providers.registry import invalidate_tenant_provider_cache
from app.repositories.runtime import session_repository
from workspace_turn_helpers import (
    _inject_cancel_marker,
    _post_message,
    _record_assistant_turn,
    _session,
)


def test_orphan_repair_cancel_race_leaves_single_cancelled_terminal(
    client,
    candidate_headers,
    monkeypatch,
):
    import app.services.candidate_workspace_turn.lifecycle as turn_lifecycle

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
    orphaned_turn_id = "turn-orphan-cancel-race"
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
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: {"choices": [{"message": {"content": "Draft ready."}}]},
    )
    invalidate_tenant_provider_cache("tenant_a")

    real_started_at = turn_lifecycle._assistant_turn_started_at
    injected = {"done": False}

    def injecting_started_at(event):
        result = real_started_at(event)
        if (
            not injected["done"]
            and isinstance(event.get("payload"), dict)
            and event["payload"].get("assistant_turn_id") == orphaned_turn_id
        ):
            injected["done"] = True
            _inject_cancel_marker(
                session_id,
                orphaned_turn_id,
                orphaned_request_message_id,
                stage="before_model_call",
            )
        return result

    monkeypatch.setattr(
        turn_lifecycle, "_assistant_turn_started_at", injecting_started_at
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": new_request_message_id},
    )

    assert response.status_code == 201, response.text
    events = session_repository.list_events(UUID(session_id))
    orphan_terminals = [
        event["event_type"]
        for event in events
        if isinstance(event["payload"], dict)
        and event["payload"].get("assistant_turn_id") == orphaned_turn_id
        and event["event_type"]
        in {
            "assistant_turn_failed",
            "assistant_turn_completed",
            "assistant_turn_cancelled",
        }
    ]
    assert orphan_terminals == ["assistant_turn_cancelled"]
    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )
    assert conversation.status_code == 200, conversation.text


def test_cancel_reports_already_finished_when_turn_completes_concurrently(
    client,
    candidate_headers,
    monkeypatch,
):
    import app.services.candidate_workspace_turn.lifecycle as turn_lifecycle

    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the kickoff note.",
    )
    turn_id = "turn-completes-during-cancel"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=request_message_id,
        turn_id=turn_id,
        terminal_event_type=None,
    )

    real_now = turn_lifecycle._now_utc
    injected = {"done": False}

    def injecting_now():
        if not injected["done"]:
            injected["done"] = True
            session_repository.append_events(
                UUID(session_id),
                [
                    {
                        "event_type": "assistant_turn_completed",
                        "producer_event_id": f"assistant-turn-terminal:{turn_id}",
                        "payload": {
                            "actor_type": "ai_assistant",
                            "assistant_turn_id": turn_id,
                            "request_message_id": request_message_id,
                            "outcome_kind": "assistant_message",
                            "assistant_message_id": "concurrent-finish",
                        },
                    }
                ],
                producer="assistant",
            )
        return real_now()

    monkeypatch.setattr(turn_lifecycle, "_now_utc", injecting_now)

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "turn_id": turn_id,
        "status": "already_finished",
    }
    events = session_repository.list_events(UUID(session_id))
    assert not any(
        event["event_type"] == "assistant_turn_cancelled" for event in events
    )


def test_cancelled_turn_projects_a_stopped_turn_item(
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
    turn_id = "turn-stopped-item"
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

    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert conversation.status_code == 200, conversation.text
    body = conversation.json()
    assert body["active_turn"] is None
    items = body["items"]
    assert [item["kind"] for item in items] == ["message", "assistant_turn"]
    message_item, stopped_item = items
    assert stopped_item["outcome"] == "stopped"
    assert stopped_item["request_message_id"] == request_message_id
    assert stopped_item["assistant_turn_id"] == turn_id
    assert stopped_item["stream_position"] > message_item["stream_position"]
    assert "can_retry" not in stopped_item
    assert "error_code" not in stopped_item
    assert not any(
        item["kind"] in {"change_set", "assistant_failure"} for item in items
    )
