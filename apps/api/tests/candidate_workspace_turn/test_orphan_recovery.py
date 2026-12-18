import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier, Event
from uuid import UUID

import pytest

from app.core.config import get_settings
from app.providers.registry import invalidate_tenant_provider_cache
from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import session_repository
from app.repositories.store import store
from workspace_turn_helpers import (
    _post_message,
    _record_assistant_turn,
    _session,
)


@pytest.mark.parametrize("pending_tool,poll_first", [(None, False), ("read", True), ("write", False)])
def test_orphan_retry_original_message_starts_fresh_and_blocks_new_turn(
    client, candidate_headers, monkeypatch, poll_first, pending_tool,
):
    from app.services.candidate_workspace_tool_invocations import request_tool_invocation
    import app.services.candidate_workspace_turn.lifecycle as turn_lifecycle

    session_id = _session()
    request_message_id = _post_message(client, candidate_headers, session_id, "Check the award terms.")
    turn_id = "turn-expired-retry"
    _record_assistant_turn(
        session_id=session_id, request_message_id=request_message_id,
        turn_id=turn_id, terminal_event_type=None,
        occurred_at=datetime.now(timezone.utc) - timedelta(minutes=16),
    )
    if pending_tool is not None:
        request_tool_invocation(
            invocation_id=turn_lifecycle._assistant_tool_invocation_id(turn_id, 0),
            tenant_id="tenant_a", session_id=session_id, assistant_turn_id=turn_id,
            request_message_id=request_message_id, step_index=0,
            provider_tool_call_id="orphan-tool", tool_name=pending_tool,
            arguments={"path": "sources/brief.md"} if pending_tool == "read" else {
                "files": [{"path": "outputs/draft.md", "content": "Draft ready."}],
            },
        )
    # The pending request, like the old turn start, has been abandoned.
    expired = datetime.now(timezone.utc) + turn_lifecycle._assistant_turn_stale_after()
    monkeypatch.setattr(turn_lifecycle, "_now_utc", lambda: expired)
    url = f"/v1/sessions/{session_id}/workspace/assistant/turn"
    conversation_url = f"/v1/sessions/{session_id}/workspace/conversation"
    if poll_first:
        assert client.get(conversation_url, headers=candidate_headers).status_code == 200
    provider_entered, release_provider = Event(), Event()

    def blocking_completion(**_kwargs):
        provider_entered.set()
        assert release_provider.wait(timeout=10)
        return {"choices": [{"message": {"content": "Draft ready."}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", blocking_completion)
    invalidate_tenant_provider_cache("tenant_a")
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(client.post, url, headers=candidate_headers,
                                 json={"request_message_id": request_message_id})
        try:
            assert provider_entered.wait(timeout=10)
            conversation = client.get(conversation_url, headers=candidate_headers)
            active = conversation.json()["active_turn"]
            assert active is not None, conversation.text
            assert active["assistant_turn_id"] != turn_id
            assert active["retry_of_assistant_turn_id"] == turn_id
            assert turn_lifecycle.assistant_turn_orphan_expires_at(
                datetime.fromisoformat(active["started_at"])
            ) > datetime.now(timezone.utc)
            failure = next(item for item in conversation.json()["items"] if item["kind"] == "assistant_failure")
            assert failure["can_retry"] is False
            new_message_id = _post_message(client, candidate_headers, session_id, "Draft the kickoff note.")
            concurrent = client.post(url, headers=candidate_headers, json={"request_message_id": new_message_id})
            assert concurrent.status_code == 409, concurrent.text
            assert concurrent.json()["error_code"] == "assistant_turn_in_progress"
        finally:
            release_provider.set()
        response = future.result(timeout=10)
    assert response.status_code == 201, response.text
    replay = client.post(url, headers=candidate_headers, json={"request_message_id": request_message_id})
    assert replay.status_code == 201, replay.text
    assert replay.json() == response.json()
    events = session_repository.list_events(session_id)
    assert sum(event["event_type"] == "assistant_turn_retry_requested" for event in events) == 1
    assert [row["message_id"] for row in workspace_service.list_messages(session_id) if row["role"] == "candidate"] == [
        request_message_id, new_message_id,
    ]


def test_concurrent_expired_polls_settle_once_and_close_requested_tools(
    client, candidate_headers, monkeypatch,
):
    from app.services.candidate_workspace_tool_invocations import request_tool_invocation
    import app.services.candidate_workspace_turn.lifecycle as turn_lifecycle

    session_id = _session()
    request_message_id = _post_message(client, candidate_headers, session_id, "Check the award terms.")
    turn_id = "turn-concurrent-orphan"
    _record_assistant_turn(
        session_id=session_id, request_message_id=request_message_id,
        turn_id=turn_id, terminal_event_type=None,
        occurred_at=datetime.now(timezone.utc) - timedelta(minutes=16),
    )
    invocation = request_tool_invocation(
        invocation_id=turn_lifecycle._assistant_tool_invocation_id(turn_id, 0),
        tenant_id="tenant_a", session_id=session_id,
        assistant_turn_id=turn_id, request_message_id=request_message_id,
        step_index=0, provider_tool_call_id="orphan-read", tool_name="read",
        arguments={"path": "sources/brief.md"},
    )
    # The pending request, like the old turn start, has been abandoned.
    expired = datetime.now(timezone.utc) + turn_lifecycle._assistant_turn_stale_after()
    monkeypatch.setattr(turn_lifecycle, "_now_utc", lambda: expired)
    both_read = Barrier(2)
    real_started_at = turn_lifecycle._assistant_turn_started_at

    def synchronized_started_at(event):
        result = real_started_at(event)
        both_read.wait(timeout=10)
        return result

    monkeypatch.setattr(turn_lifecycle, "_assistant_turn_started_at", synchronized_started_at)
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(client.get, f"/v1/sessions/{session_id}/workspace/conversation",
                                   headers=candidate_headers) for _ in range(2)]
        responses = [future.result(timeout=15) for future in futures]
    for response in responses:
        assert response.status_code == 200, response.text
        assert response.json()["active_turn"] is None
        failures = [item for item in response.json()["items"] if item["kind"] == "assistant_failure"]
        assert len(failures) == 1
        assert failures[0]["error_code"] == "assistant_turn_orphaned"
        assert failures[0]["can_retry"] is True
    events = session_repository.list_events(session_id)
    assert [event["event_type"] for event in events][-2:] == [
        "assistant_workspace_tool_failed", "assistant_turn_failed",
    ]
    assert sum(event["event_type"] == "assistant_turn_failed" for event in events) == 1
    row = store.candidate_workspace_tool_invocations[invocation["invocation_id"]]
    assert row["status"] == "failed"
    assert row["error_code"] == "assistant_turn_orphaned"


@pytest.mark.parametrize("winner", ["completion", "expiry"])
def test_completion_racing_orphan_poll_keeps_one_outcome(
    client, candidate_headers, monkeypatch, winner,
):
    import app.services.candidate_workspace_turn.lifecycle as turn_lifecycle

    session_id = _session()
    request_message_id = _post_message(client, candidate_headers, session_id, "Check the award terms.")
    provider_entered, release_provider = Event(), Event()
    expiry_checked, release_expiry = Event(), Event()

    def blocking_completion(**_kwargs):
        provider_entered.set()
        assert release_provider.wait(timeout=10)
        return {"choices": [{"message": {"content": "Draft ready."}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", blocking_completion)
    invalidate_tenant_provider_cache("tenant_a")
    real_started_at = turn_lifecycle._assistant_turn_started_at

    def pause_expiry(event):
        result = real_started_at(event)
        expiry_checked.set()
        assert release_expiry.wait(timeout=10)
        return result

    with ThreadPoolExecutor(max_workers=2) as executor:
        turn = executor.submit(client.post, f"/v1/sessions/{session_id}/workspace/assistant/turn",
                               headers=candidate_headers, json={"request_message_id": request_message_id})
        try:
            assert provider_entered.wait(timeout=10)
            monkeypatch.setattr(turn_lifecycle, "_now_utc", lambda: datetime.now(timezone.utc) + timedelta(minutes=16))
            monkeypatch.setattr(turn_lifecycle, "_assistant_turn_started_at", pause_expiry)
            poll = executor.submit(client.get, f"/v1/sessions/{session_id}/workspace/conversation", headers=candidate_headers)
            assert expiry_checked.wait(timeout=10)
            if winner == "completion":
                release_provider.set()
                response = turn.result(timeout=10)
                release_expiry.set()
                conversation = poll.result(timeout=10)
            else:
                release_expiry.set()
                conversation = poll.result(timeout=10)
                release_provider.set()
                response = turn.result(timeout=10)
        finally:
            release_provider.set()
            release_expiry.set()
    assert conversation.status_code == 200, conversation.text
    assert conversation.json()["active_turn"] is None
    events = session_repository.list_events(session_id)
    terminals = [event["event_type"] for event in events if event["event_type"] in {
        "assistant_turn_completed", "assistant_turn_failed", "assistant_turn_cancelled",
    }]
    messages = workspace_service.list_messages(session_id)
    if winner == "completion":
        assert response.status_code == 201, response.text
        assert terminals == ["assistant_turn_completed"]
        assert [row["role"] for row in messages] == ["candidate", "assistant"]
        assert conversation.json()["items"][-1]["message"]["message_id"] == response.json()["message"]["message_id"]
    else:
        assert response.status_code == 409, response.text
        assert response.json()["error_code"] == "assistant_turn_orphaned"
        assert terminals == ["assistant_turn_failed"]
        assert [row["role"] for row in messages] == ["candidate"]
        assert conversation.json()["items"][-1]["kind"] == "assistant_failure"


@pytest.mark.parametrize(("session_status", "expiry_point", "tool_name"), [
    ("active", "provider", "read"), ("submitted", "provider", "read"),
    ("active", "request", "read"), ("submitted", "request", "write"),
    ("active", "continuation", "read"), ("submitted", "continuation", "read"),
])
def test_expiry_during_provider_call_stops_before_next_tool(
    client, candidate_headers, monkeypatch, caplog, session_status, expiry_point, tool_name,
):
    import app.services.candidate_workspace_turn.lifecycle as turn_lifecycle

    session_id = _session()
    request_message_id = _post_message(client, candidate_headers, session_id, "Check the award terms.")
    window_entered, release_turn = Event(), Event()
    calls = []

    def wait_for_expiry():
        window_entered.set()
        assert release_turn.wait(timeout=10)

    real_request = store.request_candidate_workspace_tool_invocation

    def blocked_request(**kwargs):
        wait_for_expiry()
        return real_request(**kwargs)

    if expiry_point == "request":
        monkeypatch.setattr(store, "request_candidate_workspace_tool_invocation", blocked_request)
    if expiry_point == "continuation":
        real_stop_state = session_repository.assistant_turn_stop_state

        def blocked_stop_state(*args, **kwargs):
            stop = real_stop_state(*args, **kwargs)
            if calls and not window_entered.is_set():
                # Expiry commits after the provider-return check's snapshot.
                # Return that stale result so the continuation must check again.
                wait_for_expiry()
            return stop

        monkeypatch.setattr(session_repository, "assistant_turn_stop_state", blocked_stop_state)
    if tool_name == "write":
        monkeypatch.setattr(get_settings(), "model_assistant", "gemini/gemini-3.7-flash")

    def blocking_completion(**_kwargs):
        calls.append(True)
        if expiry_point == "provider":
            wait_for_expiry()
        if expiry_point == "continuation":
            return {"choices": [{"finish_reason": "length", "message": {"content": "Draft ready."}}]}
        return {"choices": [{"message": {"content": None, "tool_calls": [{
            "id": "late-read", "type": "function", "function": {
                "name": tool_name, "arguments": json.dumps(
                    {"path": "sources/brief.md"} if tool_name == "read" else {
                        "files": [{"path": "outputs/draft.md", "content": "Draft ready."}],
                    }
                ),
            },
        }]}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", blocking_completion)
    invalidate_tenant_provider_cache("tenant_a")
    with ThreadPoolExecutor(max_workers=1) as executor:
        turn = executor.submit(client.post, f"/v1/sessions/{session_id}/workspace/assistant/turn",
                               headers=candidate_headers, json={"request_message_id": request_message_id})
        try:
            assert window_entered.wait(timeout=10)
            session = session_repository.get_session(UUID(session_id))
            session_repository.save_session(session.model_copy(update={"status": session_status}))
            monkeypatch.setattr(turn_lifecycle, "_now_utc", lambda: datetime.now(timezone.utc) + timedelta(minutes=16))
            poll = client.get(f"/v1/sessions/{session_id}/workspace/conversation", headers=candidate_headers)
            assert poll.status_code == 200, poll.text
            settled = session_repository.list_events(session_id)
        finally:
            release_turn.set()
        response = turn.result(timeout=10)
    conversation = client.get(f"/v1/sessions/{session_id}/workspace/conversation", headers=candidate_headers)
    assert conversation.status_code == 200, conversation.text
    assert response.status_code == 409, response.text
    assert response.json()["error_code"] == (
        "assistant_turn_orphaned" if session_status == "active" else "candidate_workspace_mutation_closed"
    )
    assert len(calls) == 1
    assert session_repository.list_events(session_id) == settled
    assert [event["event_type"] for event in settled if event["event_type"] in {
        "assistant_turn_completed", "assistant_turn_failed", "assistant_turn_cancelled",
    }] == ["assistant_turn_failed"]
    assert store.candidate_workspace_tool_invocations.values_where(session_id=session_id) == []
    assert [row["role"] for row in workspace_service.list_messages(session_id)] == ["candidate"]
    assert "continuation provider call failed" not in caplog.text
