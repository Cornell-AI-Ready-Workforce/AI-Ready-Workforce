from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier, Event
from uuid import UUID

import pytest

from app.providers.registry import invalidate_tenant_provider_cache
from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import session_repository
from workspace_turn_helpers import (
    _post_message,
    _record_assistant_turn,
    _session,
)


@pytest.mark.parametrize("winner", ["expiry", "stop"])
def test_expiry_racing_stop_keeps_one_terminal(client, candidate_headers, monkeypatch, winner):
    import app.services.candidate_workspace_turn.events as turn_events
    import app.services.candidate_workspace_turn.lifecycle as turn_lifecycle

    session_id = _session()
    request_message_id = _post_message(client, candidate_headers, session_id, "Check the award terms.")
    turn_id = "turn-stop-expiry"
    _record_assistant_turn(
        session_id=session_id, request_message_id=request_message_id, turn_id=turn_id,
        terminal_event_type=None, occurred_at=datetime.now(timezone.utc) - timedelta(minutes=16),
    )
    both_ready, winner_done = Barrier(2), Event()
    real_append = turn_events._append_event
    winner_type = "assistant_turn_failed" if winner == "expiry" else "assistant_turn_cancelled"

    def ordered_append(sid, event_type, payload, **kwargs):
        if payload.get("assistant_turn_id") == turn_id:
            both_ready.wait(timeout=10)
            if event_type != winner_type:
                assert winner_done.wait(timeout=10)
            try:
                return real_append(sid, event_type, payload, **kwargs)
            finally:
                if event_type == winner_type:
                    winner_done.set()
        return real_append(sid, event_type, payload, **kwargs)

    monkeypatch.setattr(turn_lifecycle, "_append_event", ordered_append)
    with ThreadPoolExecutor(max_workers=2) as executor:
        poll = executor.submit(client.get, f"/v1/sessions/{session_id}/workspace/conversation", headers=candidate_headers)
        stop = executor.submit(client.post, f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
                               headers=candidate_headers, json={"request_message_id": request_message_id})
        conversation, stopped = poll.result(timeout=15), stop.result(timeout=15)
    assert conversation.status_code == stopped.status_code == 200
    assert stopped.json()["status"] == ("already_finished" if winner == "expiry" else "cancelled")
    assert conversation.json()["active_turn"] is None
    events = session_repository.list_events(session_id)
    assert [event["event_type"] for event in events if event["event_type"] in {
        "assistant_turn_completed", "assistant_turn_failed", "assistant_turn_cancelled",
    }] == [winner_type]
    last = conversation.json()["items"][-1]
    assert (last["kind"], last.get("outcome")) == (
        ("assistant_failure", None) if winner == "expiry" else ("assistant_turn", "stopped")
    )


def test_concurrent_original_message_retries_claim_one_fresh_turn(client, candidate_headers, monkeypatch):
    from app.services.memory import session_digest_service
    import app.services.candidate_workspace_turn.lifecycle as turn_lifecycle

    session_id = _session()
    request_message_id = _post_message(client, candidate_headers, session_id, "Check the award terms.")
    turn_id = "turn-two-retries"
    _record_assistant_turn(
        session_id=session_id, request_message_id=request_message_id, turn_id=turn_id,
        terminal_event_type=None, occurred_at=datetime.now(timezone.utc) - timedelta(minutes=16),
    )
    # A legacy turn prepares its digest before it can persist the start event.
    session_digest_service.refresh(UUID(session_id), tenant_id="tenant_a")
    both_read = Barrier(2)
    real_started_at = turn_lifecycle._assistant_turn_started_at

    def synchronized_started_at(event):
        result = real_started_at(event)
        if event["payload"]["assistant_turn_id"] == turn_id:
            both_read.wait(timeout=10)
        return result

    monkeypatch.setattr(turn_lifecycle, "_assistant_turn_started_at", synchronized_started_at)
    calls = []

    def completion(**_kwargs):
        calls.append(True)
        return {"choices": [{"message": {"content": "Draft ready."}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")
    url = f"/v1/sessions/{session_id}/workspace/assistant/turn"
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(client.post, url, headers=candidate_headers,
                                   json={"request_message_id": request_message_id}) for _ in range(2)]
        responses = [future.result(timeout=15) for future in futures]
    assert any(response.status_code == 201 for response in responses)
    for response in responses:
        assert response.status_code in {201, 409}, response.text
        if response.status_code == 409:
            assert response.json()["error_code"] == "assistant_turn_in_progress"
    replay = client.post(url, headers=candidate_headers, json={"request_message_id": request_message_id})
    assert replay.status_code == 201, replay.text
    assert replay.json() == next(response.json() for response in responses if response.status_code == 201)
    assert len(calls) == 1
    events = session_repository.list_events(session_id)
    retries = [event for event in events if event["event_type"] == "assistant_turn_retry_requested"]
    assert len(retries) == 1
    assert retries[0]["payload"]["retry_of_assistant_turn_id"] == turn_id
    retry_id = retries[0]["payload"]["assistant_turn_id"]
    assert retry_id != turn_id
    assert sum(event["event_type"] == "assistant_turn_started"
               and event["payload"]["assistant_turn_id"] == retry_id for event in events) == 1
    assert [row["role"] for row in workspace_service.list_messages(session_id)] == ["candidate", "assistant"]


def test_assistant_turn_retry_rejects_young_other_turn_without_writing_claim(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    failed_request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Check the award terms.",
    )
    active_request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the kickoff note.",
    )
    failed_turn_id = "turn-failed-for-retry"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=failed_request_message_id,
        turn_id=failed_turn_id,
        terminal_event_type="assistant_turn_failed",
    )
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=active_request_message_id,
        turn_id="turn-active-other-request",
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
        json={
            "request_message_id": failed_request_message_id,
            "retry_of_assistant_turn_id": failed_turn_id,
        },
    )

    assert response.status_code == 409
    assert response.json()["error_code"] == "assistant_turn_in_progress"
    assert session_repository.list_events(UUID(session_id)) == before_events
