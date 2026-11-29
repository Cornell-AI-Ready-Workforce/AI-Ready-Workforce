import json

from app.providers.registry import invalidate_tenant_provider_cache
from app.repositories.runtime import session_repository
from app.repositories.store import store
from workspace_turn_helpers import (
    _artifact,
    _patch_arguments,
    _post_message,
    _session,
)


def test_assistant_turn_fails_capped_mutation_without_staging_changeset(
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
    calls: list[dict] = []

    def assistant_completion(**kwargs):
        calls.append(kwargs)
        return {
            "choices": [
                {
                    "finish_reason": "length",
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_capped_patch",
                                "type": "function",
                                "function": {
                                    "name": "patch",
                                    "arguments": json.dumps(
                                        _patch_arguments(
                                            artifact,
                                            "Before\n\nThank you.",
                                            summary="Add kickoff email closing",
                                            rationale="The candidate requested the edit.",
                                        )
                                    ),
                                },
                            }
                        ],
                    },
                }
            ]
        }

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        assistant_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 409
    assert response.json()["error_code"] == "assistant_changeset_prepare_failed"
    assert len(calls) == 1
    assert not [row for row in store.candidate_workspace_change_sets.values() if row["session_id"] == session_id]
    invocation = list(store.candidate_workspace_tool_invocations.values())[0]
    assert invocation["status"] == "failed"
    assert invocation["error_code"] == "assistant_changeset_prepare_failed"
    assert [
        event["event_type"]
        for event in session_repository.list_events(session_id)
        if event["event_type"]
        in {
            "assistant_changeset_prepare_requested",
            "assistant_changeset_prepare_failed",
            "assistant_workspace_tool_failed",
        }
    ] == [
        "assistant_changeset_prepare_requested",
        "assistant_changeset_prepare_failed",
        "assistant_workspace_tool_failed",
    ]
