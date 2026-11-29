import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from app.providers.registry import invalidate_tenant_provider_cache
from app.repositories.runtime import session_repository
from workspace_turn_helpers import (
    _artifact,
    _patch_arguments,
    _post_message,
    _record_assistant_turn,
    _session,
)


def test_assistant_turn_concurrent_retry_is_single_flight(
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
        "Add a concise closing sentence to the kickoff email.",
    )
    provider_entered = Event()
    release_provider = Event()
    completion_count = 0

    def blocking_completion(**kwargs):
        nonlocal completion_count
        completion_count += 1
        provider_entered.set()
        assert release_provider.wait(timeout=5)
        return {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_single_flight",
                                "type": "function",
                                "function": {
                                    "name": "patch",
                                    "arguments": json.dumps(
                                        _patch_arguments(
                                            artifact,
                                            "Before\n\nThank you.",
                                            summary="Add kickoff email closing",
                                            rationale="Candidate requested the edit.",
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
        blocking_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")

    with ThreadPoolExecutor(max_workers=1) as executor:
        owner_future = executor.submit(
            client.post,
            f"/v1/sessions/{session_id}/workspace/assistant/turn",
            headers=candidate_headers,
            json={"request_message_id": request_message_id},
        )
        assert provider_entered.wait(timeout=5)
        concurrent = client.post(
            f"/v1/sessions/{session_id}/workspace/assistant/turn",
            headers=candidate_headers,
            json={"request_message_id": request_message_id},
        )
        release_provider.set()
        owner = owner_future.result(timeout=5)

    assert concurrent.status_code == 409
    assert concurrent.json()["error_code"] == "assistant_turn_in_progress"
    assert owner.status_code == 201
    assert completion_count == 1
    assert len(
        [
            event
            for event in session_repository.list_events(session_id)
            if event["event_type"] == "changeset_created"
        ]
    ) == 1


@pytest.mark.parametrize(
    ("assistant_persona", "filename", "expected_filename"),
    [
        (
            "generic_v3",
            "Criteria for scoring the venues ground truth expected answer session_submitted stage_2.md",
            "Criteria for scoring the venues ground truth expected answer session_submitted stage_2.md",
        ),
        (None, "session_submitted stage_2.md", "the final submission the 2 stage.md"),
    ],
)
def test_assistant_turn_progress_shows_the_next_call_while_generation_is_pending(
    client,
    candidate_headers,
    monkeypatch,
    assistant_persona,
    filename,
    expected_filename,
):
    if assistant_persona == "generic_v3":
        from test_assistant_persona_v3 import _v3_session

        session_id = str(_v3_session().id)
    else:
        session_id = _session()
    artifact = _artifact(session_id, path=f"outputs/{filename}")
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Read the kickoff email and summarize it.",
    )
    generation_entered = Event()
    release_generation = Event()
    completion_count = 0

    def assistant_completion(**_kwargs):
        nonlocal completion_count
        completion_count += 1
        if completion_count == 1:
            return {
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_read_before_generation",
                                    "type": "function",
                                    "function": {
                                        "name": "read",
                                        "arguments": json.dumps(
                                            {"artifact_id": artifact["artifact_id"]}
                                        ),
                                    },
                                }
                            ],
                        }
                    }
                ]
            }
        generation_entered.set()
        assert release_generation.wait(timeout=5)
        return {"choices": [{"message": {"content": "The draft says Before."}}]}

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        assistant_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")

    with ThreadPoolExecutor(max_workers=1) as executor:
        turn_future = executor.submit(
            client.post,
            f"/v1/sessions/{session_id}/workspace/assistant/turn",
            headers=candidate_headers,
            json={"request_message_id": request_message_id},
        )
        assert generation_entered.wait(timeout=5)
        conversation = client.get(
            f"/v1/sessions/{session_id}/workspace/conversation",
            headers=candidate_headers,
        )
        release_generation.set()
        response = turn_future.result(timeout=5)

    assert conversation.status_code == 200, conversation.text
    steps = conversation.json()["active_turn"]["progress"]["steps"]
    assert [(step["kind"], step.get("label"), step["ended_at"] is None) for step in steps] == [
        ("model", None, False),
        ("tool", f"Read {expected_filename}", False),
        ("model", None, True),
    ]
    assert response.status_code == 201, response.text
    completed_conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )
    assert completed_conversation.status_code == 200, completed_conversation.text
    turn = next(
        item for item in completed_conversation.json()["items"]
        if item["kind"] == "assistant_turn"
    )
    assert [step["label"] for step in turn["steps"] if step["kind"] == "tool"] == [f"Read {expected_filename}"]


def test_distinct_turn_start_after_unlocked_check_is_refused_under_lock(
    client,
    candidate_headers,
    monkeypatch,
):
    import app.services.candidate_workspace_assistant_turn as turn_module
    import app.services.candidate_workspace_turn.lifecycle as turn_lifecycle

    session_id = _session()
    first_message_id = _post_message(
        client, candidate_headers, session_id, "Draft the kickoff note."
    )
    competing_message_id = _post_message(
        client, candidate_headers, session_id, "Summarize the brief."
    )
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: {"choices": [{"message": {"content": "Draft ready."}}]},
    )
    invalidate_tenant_provider_cache("tenant_a")
    real_guard = turn_lifecycle._guard_assistant_turn_start

    def guard_then_competing_start(claimed_session_id):
        real_guard(claimed_session_id)
        # The competing request passed the same unlocked check and appended first.
        _record_assistant_turn(
            session_id=session_id,
            request_message_id=competing_message_id,
            turn_id="competing-turn",
            terminal_event_type=None,
        )

    monkeypatch.setattr(
        turn_module, "_guard_assistant_turn_start", guard_then_competing_start
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": first_message_id},
    )

    assert response.status_code == 409, response.text
    assert response.json()["error_code"] == "assistant_turn_in_progress"
    starts = [
        event["payload"]["assistant_turn_id"]
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "assistant_turn_started"
    ]
    assert starts == ["competing-turn"]
    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )
    assert conversation.status_code == 200, conversation.text
    assert conversation.json()["active_turn"]["assistant_turn_id"] == "competing-turn"


def test_refused_retry_start_leaves_the_failed_turn_retryable(
    client,
    candidate_headers,
    monkeypatch,
):
    import app.services.candidate_workspace_assistant_turn as turn_module
    import app.services.candidate_workspace_turn.lifecycle as turn_lifecycle

    session_id = _session()
    retry_message_id = _post_message(
        client, candidate_headers, session_id, "Draft the kickoff note."
    )
    competing_message_id = _post_message(
        client, candidate_headers, session_id, "Summarize the brief."
    )
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=retry_message_id,
        turn_id="failed-turn",
        terminal_event_type="assistant_turn_failed",
    )
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: {"choices": [{"message": {"content": "Draft ready."}}]},
    )
    invalidate_tenant_provider_cache("tenant_a")
    real_guard = turn_lifecycle._guard_assistant_turn_start

    def guard_then_competing_start(claimed_session_id):
        real_guard(claimed_session_id)
        _record_assistant_turn(
            session_id=session_id,
            request_message_id=competing_message_id,
            turn_id="competing-turn",
            terminal_event_type=None,
        )

    monkeypatch.setattr(
        turn_module, "_guard_assistant_turn_start", guard_then_competing_start
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={
            "request_message_id": retry_message_id,
            "retry_of_assistant_turn_id": "failed-turn",
        },
    )

    assert response.status_code == 409, response.text
    assert response.json()["error_code"] == "assistant_turn_in_progress"
    assert not any(
        event["event_type"] == "assistant_turn_retry_requested"
        for event in session_repository.list_events(session_id)
    )
    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )
    assert conversation.status_code == 200, conversation.text
    failure = next(
        item for item in conversation.json()["items"]
        if item["kind"] == "assistant_failure"
    )
    assert failure["assistant_turn_id"] == "failed-turn"
    assert failure["can_retry"] is True
