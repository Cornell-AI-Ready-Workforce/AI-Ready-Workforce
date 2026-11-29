import json
from uuid import NAMESPACE_URL, uuid5

import pytest

from workspace_helpers import seed_legacy_workspace_changeset, seed_requested_tool_invocation

from app.providers.registry import invalidate_tenant_provider_cache
from app.services.ai_assistant_tools import ai_assistant_host
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_tool_invocations import (
    complete_changeset_tool_invocation,
)
from app.repositories.runtime import session_repository
from app.repositories.store import store
from workspace_turn_helpers import (
    _artifact,
    _operation,
    _patch_arguments,
    _post_message,
    _session,
)


def test_assistant_turn_rejects_terminal_proposal_without_prepare_chain(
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
    changeset = seed_legacy_workspace_changeset(
        session_id=session_id,
        summary="Revise kickoff email",
        rationale="Candidate requested the edit.",
        operations=[_operation(artifact, "After")],
    )
    turn_id = "turn_corrupt"
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_turn_started",
                "payload": {
                    "actor_type": "ai_assistant",
                    "assistant_turn_id": turn_id,
                    "request_message_id": request_message_id,
                    "candidate_id": "candidate_1",
                },
            },
            {
                "event_type": "assistant_turn_completed",
                "payload": {
                    "actor_type": "ai_assistant",
                    "assistant_turn_id": turn_id,
                    "request_message_id": request_message_id,
                    "provider_tool_call_id": "call_corrupt",
                    "outcome_kind": "change_set",
                    "changeset_id": changeset["changeset_id"],
                },
            },
        ],
        producer="assistant",
    )

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("provider must not be reinvoked")
        ),
    )
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 409
    assert response.json()["error_code"] == "assistant_turn_state_malformed"


def test_assistant_turn_rejects_duplicate_prepare_completion_on_replay(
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

    def assistant_completion(**_kwargs):
        return {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_replay",
                                "type": "function",
                                "function": {
                                    "name": "patch",
                                    "arguments": json.dumps(
                                        _patch_arguments(
                                            artifact,
                                            "After",
                                            summary="Revise kickoff email",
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
        assistant_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")
    first = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    assert first.status_code == 201
    completed = next(
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "assistant_changeset_prepare_completed"
    )
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_changeset_prepare_completed",
                "payload": {
                    **completed["payload"],
                    "provider_tool_call_id": "call_mismatched",
                },
            }
        ],
        producer="assistant_changeset",
    )

    replay = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert replay.status_code == 409
    assert replay.json()["error_code"] == "assistant_turn_state_malformed"


def test_assistant_turn_rejects_changeset_content_digest_mismatch_on_replay(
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

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_digest",
                                "type": "function",
                                "function": {
                                    "name": "patch",
                                    "arguments": json.dumps(
                                        _patch_arguments(
                                            artifact,
                                            "After",
                                            summary="Revise kickoff email",
                                            rationale="Candidate requested the edit.",
                                        )
                                    ),
                                },
                            }
                        ],
                    }
                }
            ]
        },
    )
    invalidate_tenant_provider_cache("tenant_a")
    first = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    assert first.status_code == 201
    changeset_id = first.json()["changeset"]["changeset_id"]
    corrupted = store.candidate_workspace_change_sets[changeset_id]
    operation = corrupted["operations"][0]
    corrupted["operations"] = [
        {
            **operation,
            "operation_payload": {"content": "Tampered after persistence"},
            "after_preview": "Tampered after persistence",
        }
    ]
    store.candidate_workspace_change_sets[changeset_id] = corrupted

    replay = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert replay.status_code == 409
    assert replay.json()["error_code"] == "assistant_turn_state_malformed"


@pytest.fixture
def completed_prepare(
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
    turn_id = "turn_recover"
    tool_call_id = "call_recover"
    invocation_id = str(
        uuid5(
            NAMESPACE_URL,
            f"aiw:candidate-workspace-assistant-tool:{turn_id}:0",
        )
    )
    arguments = _patch_arguments(
        artifact,
        "After",
        summary="Revise kickoff email",
        rationale="Candidate requested the edit.",
    )
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_turn_started",
                "payload": {
                    "actor_type": "ai_assistant",
                    "assistant_turn_id": turn_id,
                    "request_message_id": request_message_id,
                    "candidate_id": "candidate_1",
                },
            },
            {
                "event_type": "assistant_workspace_tool_requested",
                "payload": {
                    "actor_type": "ai_assistant",
                    "assistant_turn_id": turn_id,
                    "request_message_id": request_message_id,
                    "assistant_tool_invocation_id": invocation_id,
                    "provider_tool_call_id": tool_call_id,
                    "step_index": 0,
                    "tool_name": "patch",
                },
            },
        ],
        producer="assistant",
    )
    invocation = seed_requested_tool_invocation(
        invocation_id=invocation_id,
        tenant_id="tenant_a",
        session_id=session_id,
        assistant_turn_id=turn_id,
        request_message_id=request_message_id,
        step_index=0,
        provider_tool_call_id=tool_call_id,
        tool_name="patch",
        arguments=arguments,
    )
    completed = complete_changeset_tool_invocation(
        invocation,
        ai_assistant_host.compile_changeset_tool_call(
            session_id=session_id,
            tool_name="patch",
            arguments=arguments,
        ),
        27,
    )
    changeset = workspace_service.get_changeset(completed["result"]["changeset_id"])
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("provider must not be reinvoked")
        ),
    )
    invalidate_tenant_provider_cache("tenant_a")
    return session_id, request_message_id, changeset


def test_assistant_turn_recovers_completed_prepare_missing_turn_terminal(
    client,
    candidate_headers,
    completed_prepare,
):
    session_id, request_message_id, changeset = completed_prepare

    recovered = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert recovered.status_code == 201
    assert recovered.json()["changeset"]["changeset_id"] == changeset["changeset_id"]
    assert len(
        [
            event
            for event in session_repository.list_events(session_id)
            if event["event_type"] == "assistant_turn_completed"
        ]
    ) == 1


def test_assistant_turn_does_not_recover_terminal_for_cross_session_changeset(
    client,
    candidate_headers,
    completed_prepare,
):
    session_id, request_message_id, changeset = completed_prepare
    other_session_id = _session()
    # Completion binds the changeset to its invocation's session; corrupt only that link.
    changeset["session_id"] = other_session_id
    store.candidate_workspace_change_sets[changeset["changeset_id"]] = changeset

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 409
    assert response.json()["error_code"] == "assistant_turn_state_malformed"
    assert not any(
        event["event_type"] == "assistant_turn_completed"
        for event in session_repository.list_events(session_id)
    )
