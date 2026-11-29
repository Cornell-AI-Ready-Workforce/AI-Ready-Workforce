import pytest

from app.providers.registry import invalidate_tenant_provider_cache
from app.repositories.runtime import session_repository
from workspace_turn_helpers import (
    _post_message,
    _session,
)


def test_assistant_turn_provider_failure_is_sanitized_and_terminally_idempotent(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "What source should I check?",
    )
    completion_count = 0

    def unavailable_completion(**kwargs):
        nonlocal completion_count
        completion_count += 1
        raise TimeoutError("sensitive provider detail")

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        unavailable_completion,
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

    assert first.status_code == second.status_code == 503
    assert first.json()["error_code"] == "assistant_turn_provider_unavailable"
    assert second.json()["error_code"] == "assistant_turn_provider_unavailable"
    assert "sensitive provider detail" not in str(first.json())
    assert "sensitive provider detail" not in str(session_repository.list_events(session_id))
    assert completion_count == 1


def test_assistant_turn_provider_setup_failure_is_sanitized_and_retryable(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "What source should I check?",
    )

    def unavailable_provider_setup(**kwargs):
        raise RuntimeError("sensitive provider catalog detail")

    monkeypatch.setattr(
        "app.services.candidate_workspace_assistant_turn.prepare_assistant_interaction",
        unavailable_provider_setup,
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 503
    assert response.json()["error_code"] == "assistant_turn_provider_unavailable"
    assert conversation.status_code == 200
    failure = next(
        item
        for item in conversation.json()["items"]
        if item["kind"] == "assistant_failure"
    )
    assert failure["request_message_id"] == request_message_id
    assert failure["error_code"] == "assistant_turn_provider_unavailable"
    assert failure["can_retry"] is True
    assert "sensitive provider catalog detail" not in str(response.json())
    assert "sensitive provider catalog detail" not in str(
        session_repository.list_events(session_id)
    )


@pytest.mark.parametrize("failure_site", ["setup", "turn"])
def test_assistant_turn_stores_error_code_without_detail(client, candidate_headers, monkeypatch, failure_site):
    from app.services import candidate_workspace_assistant_turn as turn
    import app.services.candidate_workspace_turn.errors as turn_errors

    session_id = _session()
    request_id = _post_message(client, candidate_headers, session_id, "REQUEST_MARKER")

    def fail(*args, **kwargs):
        raise turn_errors.CandidateWorkspaceAssistantTurnError("assistant_turn_state_malformed:detail")

    if failure_site == "setup":
        monkeypatch.setattr(turn, "_assistant_request_content", fail)
    else:
        monkeypatch.setattr("app.providers.litellm_provider.LiteLLMProvider.workspace_turn", fail)
    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
        json={"request_message_id": request_id},
    )
    assert response.status_code == 409
    assert response.json()["error_code"] == "assistant_turn_state_malformed"
    events = [event for event in session_repository.list_events(session_id) if event["event_type"] == "assistant_turn_failed"]
    assert len(events) == 1
    assert events[0]["payload"]["error_code"] == "assistant_turn_state_malformed"
    assert client.get(f"/v1/sessions/{session_id}/workspace/conversation", headers=candidate_headers).status_code == 200
