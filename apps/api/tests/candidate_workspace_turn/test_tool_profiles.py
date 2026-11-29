import json

from app.providers.registry import invalidate_tenant_provider_cache
from workspace_turn_helpers import (
    _artifact,
    _post_message,
    _session,
)


def test_assistant_turn_exposes_edit_and_write_only_for_targeted_model_profile(
    docker_executor_backend,
    client,
    candidate_headers,
    admin_headers,
    monkeypatch,
):
    configured = client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={"ai_policy": {"model_id": "anthropic/claude-opus-4-6"}},
    )
    assert configured.status_code == 200
    session_id = _session()
    artifact = _artifact(session_id)
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the kickoff email.",
    )
    captured: dict = {}

    def assistant_completion(**kwargs):
        captured.update(kwargs)
        return {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_edit_profile",
                                "type": "function",
                                "function": {
                                    "name": "edit",
                                    "arguments": json.dumps(
                                        {
                                            "summary": "Revise kickoff email",
                                            "rationale": "Candidate requested the edit.",
                                            "changes": [
                                                {
                                                    "path": "outputs/kickoff_email.md",
                                                    "base_revision_id": artifact[
                                                        "latest_revision_id"
                                                    ],
                                                    "old_text": "Before",
                                                    "new_text": "After",
                                                }
                                            ],
                                        }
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

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 201
    assert response.json()["kind"] == "change_set"
    tool_names = [tool["function"]["name"] for tool in captured["tools"]]
    assert tool_names == [
        "read",
        "glob",
        "grep",
        "question",
        "shell",
        "edit",
        "write",
    ]
    assert "patch" not in tool_names
