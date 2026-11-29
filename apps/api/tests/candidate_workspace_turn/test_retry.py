import json

from app.providers.registry import invalidate_tenant_provider_cache
from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import session_repository
from workspace_turn_helpers import (
    _artifact,
    _patch_arguments,
    _post_message,
    _record_assistant_turn,
    _session,
)


def test_assistant_turn_explicit_retry_runs_failed_turn_once_and_replays(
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
    provider_max_retries: list[int | None] = []

    def fail_then_recover(**kwargs):
        nonlocal completion_count
        completion_count += 1
        provider_max_retries.append(kwargs.get("max_retries"))
        if completion_count == 1:
            raise TimeoutError("temporary provider outage")
        return {
            "choices": [
                {
                    "message": {
                        "content": "Check the visible award terms before editing."
                    }
                }
            ]
        }

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        fail_then_recover,
    )
    invalidate_tenant_provider_cache("tenant_a")

    failed = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    ordinary_replay = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    failed_turn_id = next(
        event["payload"]["assistant_turn_id"]
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "assistant_turn_failed"
    )
    retry_request = {
        "request_message_id": request_message_id,
        "retry_of_assistant_turn_id": failed_turn_id,
    }
    retried = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json=retry_request,
    )
    retry_replay = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json=retry_request,
    )

    assert failed.status_code == ordinary_replay.status_code == 503
    assert retried.status_code == retry_replay.status_code == 201
    assert retried.json()["message"]["message_id"] == (
        retry_replay.json()["message"]["message_id"]
    )
    assert retried.json()["message"]["body"] == (
        "Check the visible award terms before editing."
    )
    retry_turn_id = retried.json()["message"]["metadata"]["assistant_turn_id"]
    assert retry_turn_id != failed_turn_id
    assert completion_count == 2
    assert provider_max_retries == [0, 0]
    retry_events = [
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "assistant_turn_retry_requested"
    ]
    assert len(retry_events) == 1
    assert retry_events[0]["payload"] == {
        "assistant_persona": "legacy",
        "actor_type": "candidate",
        "assistant_turn_id": retry_turn_id,
        "candidate_id": "candidate_1",
        "request_message_id": request_message_id,
        "retry_of_assistant_turn_id": failed_turn_id,
    }


def test_assistant_turn_explicit_retry_applies_change_once(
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

    def fail_then_prepare(**_kwargs):
        nonlocal completion_count
        completion_count += 1
        if completion_count == 1:
            raise TimeoutError("temporary provider outage")
        return {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_retry_prepare",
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
            ]
        }

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        fail_then_prepare,
    )
    invalidate_tenant_provider_cache("tenant_a")
    failed = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    failed_turn_id = next(
        event["payload"]["assistant_turn_id"]
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "assistant_turn_failed"
    )
    retry_request = {
        "request_message_id": request_message_id,
        "retry_of_assistant_turn_id": failed_turn_id,
    }

    retried = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json=retry_request,
    )
    retry_replay = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json=retry_request,
    )

    assert failed.status_code == 503
    assert retried.status_code == retry_replay.status_code == 201
    assert retried.json()["kind"] == "change_set"
    assert retried.json()["changeset"]["status"] == "applied"
    assert retried.json()["changeset"]["changeset_id"] == (
        retry_replay.json()["changeset"]["changeset_id"]
    )
    current_artifact = workspace_service.get_artifact(artifact["artifact_id"])
    assert current_artifact["latest_revision_id"] != initial_revision_id
    assert current_artifact["latest_revision"]["content"] == "Before\n\nThank you."
    assert completion_count == 2


def test_assistant_turn_explicit_retry_rejects_completed_turn_without_provider_call(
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

    def successful_completion(**_kwargs):
        nonlocal completion_count
        completion_count += 1
        return {"choices": [{"message": {"content": "Check the award terms."}}]}

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        successful_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")
    completed = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    completed_turn_id = completed.json()["message"]["metadata"][
        "assistant_turn_id"
    ]

    retry = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={
            "request_message_id": request_message_id,
            "retry_of_assistant_turn_id": completed_turn_id,
        },
    )

    assert completed.status_code == 201
    assert retry.status_code == 409
    assert retry.json()["error_code"] == "assistant_turn_retry_not_failed"
    assert completion_count == 1


def test_assistant_turn_explicit_retry_rejects_in_progress_turn_without_provider_call(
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
    in_progress_turn_id = "turn-in-progress"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=request_message_id,
        turn_id=in_progress_turn_id,
        terminal_event_type=None,
    )
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("provider must not be called")
        ),
    )
    invalidate_tenant_provider_cache("tenant_a")

    retry = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={
            "request_message_id": request_message_id,
            "retry_of_assistant_turn_id": in_progress_turn_id,
        },
    )

    assert retry.status_code == 409
    assert retry.json()["error_code"] == "assistant_turn_retry_not_failed"


def test_assistant_turn_explicit_retry_rejects_mismatched_and_cross_session_turns(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    original_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "What source should I check?",
    )
    other_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "What should I change?",
    )
    failed_turn_id = "turn-for-original-message"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=original_message_id,
        turn_id=failed_turn_id,
        terminal_event_type="assistant_turn_failed",
    )
    wrong_candidate_turn_id = "turn-for-other-candidate"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=other_message_id,
        turn_id=wrong_candidate_turn_id,
        terminal_event_type="assistant_turn_failed",
        candidate_id="candidate_2",
    )
    other_session_id = _session()
    other_session_message_id = _post_message(
        client,
        candidate_headers,
        other_session_id,
        "Check this other session.",
    )
    cross_session_turn_id = "turn-from-other-session"
    _record_assistant_turn(
        session_id=other_session_id,
        request_message_id=other_session_message_id,
        turn_id=cross_session_turn_id,
        terminal_event_type="assistant_turn_failed",
    )
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("provider must not be called")
        ),
    )
    invalidate_tenant_provider_cache("tenant_a")

    mismatched = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={
            "request_message_id": other_message_id,
            "retry_of_assistant_turn_id": failed_turn_id,
        },
    )
    cross_session = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={
            "request_message_id": other_message_id,
            "retry_of_assistant_turn_id": cross_session_turn_id,
        },
    )
    wrong_candidate = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={
            "request_message_id": other_message_id,
            "retry_of_assistant_turn_id": wrong_candidate_turn_id,
        },
    )

    assert (
        mismatched.status_code
        == cross_session.status_code
        == wrong_candidate.status_code
        == 409
    )
    assert mismatched.json()["error_code"] == "assistant_turn_retry_mismatch"
    assert cross_session.json()["error_code"] == "assistant_turn_retry_not_found"
    assert wrong_candidate.json()["error_code"] == "assistant_turn_retry_mismatch"
