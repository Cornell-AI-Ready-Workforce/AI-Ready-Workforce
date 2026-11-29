from uuid import NAMESPACE_URL, UUID, uuid5

from app.providers.registry import invalidate_tenant_provider_cache
from app.repositories.runtime import session_repository
from workspace_turn_helpers import (
    _inject_cancel_marker,
    _post_message,
    _record_assistant_turn,
    _retry_turn_id,
    _session,
)


def test_assistant_turn_pre_start_cancel_is_idempotent(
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
    url = f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel"
    payload = {"request_message_id": request_message_id}

    first = client.post(url, headers=candidate_headers, json=payload)
    second = client.post(url, headers=candidate_headers, json=payload)

    turn_id = str(
        uuid5(
            NAMESPACE_URL,
            f"aiw:candidate-workspace-assistant-turn:{session_id}:{request_message_id}",
        )
    )
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json() == {
        "turn_id": turn_id,
        "status": "cancelled",
    }
    assert sum(
        event["event_type"] == "assistant_turn_cancelled"
        for event in session_repository.list_events(UUID(session_id))
    ) == 1


def test_pre_start_cancelled_turn_never_starts_or_calls_model(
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
    cancel = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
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
        json={"request_message_id": request_message_id},
    )

    assert cancel.status_code == 200, cancel.text
    assert response.status_code == 201, response.text
    assert response.json()["outcome"] == "cancelled"
    assert response.json()["turn_id"] == cancel.json()["turn_id"]
    assert completion_count == 0
    assert not any(
        event["event_type"] == "assistant_turn_started"
        for event in session_repository.list_events(UUID(session_id))
    )


def test_assistant_turn_cancel_rejects_wrong_role(
    client,
    admin_headers,
):
    session_id = _session()

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
        headers=admin_headers,
        json={"request_message_id": "unused"},
    )

    assert response.status_code == 403


def test_pre_start_cancel_committed_at_start_claim_vetoes_started_event(
    client,
    candidate_headers,
    monkeypatch,
):
    import app.services.candidate_workspace_assistant_turn as turn_module
    import app.services.candidate_workspace_turn.lifecycle as turn_lifecycle

    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the kickoff note.",
    )
    turn_id = str(
        uuid5(
            NAMESPACE_URL,
            f"aiw:candidate-workspace-assistant-turn:{session_id}:{request_message_id}",
        )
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
    real_guard = turn_lifecycle._guard_assistant_turn_start
    injected = False

    def guard_and_cancel(claimed_session_id):
        nonlocal injected
        real_guard(claimed_session_id)
        if not injected:
            injected = True
            _inject_cancel_marker(
                session_id,
                turn_id,
                request_message_id,
                stage="pre_start",
            )

    monkeypatch.setattr(turn_module, "_guard_assistant_turn_start", guard_and_cancel)

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 201, response.text
    assert response.json()["outcome"] == "cancelled"
    assert response.json()["turn_id"] == turn_id
    assert completion_count == 0
    events = session_repository.list_events(UUID(session_id))
    assert not any(
        event["event_type"] == "assistant_turn_started" for event in events
    )
    assert sum(
        event["event_type"] == "assistant_turn_cancelled" for event in events
    ) == 1


def test_retry_pre_start_cancel_committed_at_claim_vetoes_started_event(
    client,
    candidate_headers,
    monkeypatch,
):
    import app.services.candidate_workspace_assistant_turn as turn_module
    import app.services.candidate_workspace_turn.lifecycle as turn_lifecycle

    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the kickoff note.",
    )
    failed_turn_id = "failed-turn-before-retry-claim-race"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=request_message_id,
        turn_id=failed_turn_id,
        terminal_event_type="assistant_turn_failed",
    )
    retry_turn_id = _retry_turn_id(
        session_id,
        request_message_id,
        failed_turn_id,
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
    real_guard = turn_lifecycle._guard_assistant_turn_start
    injected = False

    def guard_and_cancel(claimed_session_id):
        nonlocal injected
        real_guard(claimed_session_id)
        if not injected:
            injected = True
            _inject_cancel_marker(
                session_id,
                retry_turn_id,
                request_message_id,
                stage="pre_start",
                retry_of_assistant_turn_id=failed_turn_id,
            )

    monkeypatch.setattr(turn_module, "_guard_assistant_turn_start", guard_and_cancel)

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={
            "request_message_id": request_message_id,
            "retry_of_assistant_turn_id": failed_turn_id,
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["kind"] == "cancelled"
    assert response.json()["turn_id"] == retry_turn_id
    assert completion_count == 0
    events = session_repository.list_events(UUID(session_id))
    assert not any(
        event["event_type"] == "assistant_turn_started"
        and event["payload"].get("assistant_turn_id") == retry_turn_id
        for event in events
    )
    assert sum(
        event["event_type"] == "assistant_turn_cancelled"
        and event["payload"].get("assistant_turn_id") == retry_turn_id
        for event in events
    ) == 1
