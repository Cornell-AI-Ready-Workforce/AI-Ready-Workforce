import json

import pytest

from app.core.config import get_settings
from app.providers.registry import invalidate_tenant_provider_cache
from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import session_repository
from workspace_turn_helpers import (
    _artifact,
    _post_message,
    _session,
)


@pytest.mark.parametrize('retry', [True, False])
def test_assistant_turn_returns_write_compile_error_to_model_then_prepares_changeset(
    client,
    candidate_headers,
    monkeypatch,
    retry,
):
    session_id = _session()
    artifact = _artifact(session_id)
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the kickoff email.",
    )
    provider_calls: list[dict] = []

    def assistant_completion(**kwargs):
        provider_calls.append(kwargs)
        invalid = len(provider_calls) == 1
        if not invalid and not retry:
            return {'choices': [{'message': {'content': 'Done.'}}]}
        return {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": f"call_write_{len(provider_calls)}",
                                "type": "function",
                                "function": {
                                    "name": "write",
                                    "arguments": json.dumps(
                                        {
                                            "summary": "Revise kickoff email",
                                            "rationale": "Candidate requested the edit.",
                                            "files": [
                                                {
                                                    "path": "outputs/kickoff_email.md",
                                                    "content": "After",
                                                    "base_revision_id": artifact[
                                                        "latest_revision_id"
                                                    ],
                                                    **(
                                                        {"unexpected": "invalid"}
                                                        if invalid
                                                        else {}
                                                    ),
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
    monkeypatch.setattr(
        get_settings(),
        "model_assistant",
        "gemini/gemini-3.7-flash",
    )
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    assert response.status_code == 201, response.text
    if not retry:
        assert response.json()['message']['body'] == 'Done.'
        assert 'Correct the write call' not in response.text
        saved = workspace_service.get_artifact(artifact['artifact_id'])['latest_revision']
        assert saved['revision_id'] == artifact['latest_revision_id']
        assert saved['content'] == 'Before'
        return
    assert response.json()["kind"] == "change_set"
    assert response.json()["changeset"]["status"] == "applied"
    assert len(provider_calls) == 2
    tool_result = json.loads(provider_calls[1]["messages"][-1]["content"])
    assert tool_result["ok"] is False
    assert tool_result["error_code"] == "write_file_invalid"
    assert "Correct the write call" in tool_result["message"]
    event_types = [
        event["event_type"]
        for event in session_repository.list_events(session_id)
    ]
    assert event_types.count("assistant_changeset_prepare_failed") == 1
    assert "assistant_turn_failed" not in event_types


def test_assistant_turn_returns_edit_text_not_found_to_model_then_retries(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    artifact = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="report",
        title="Current plan",
        content="Before",
        created_by_actor="candidate",
        metadata={"path": "outputs/current-plan.md"},
    )
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the current plan.",
    )
    provider_calls: list[dict] = []

    def assistant_completion(**kwargs):
        provider_calls.append(kwargs)
        old_text = "Wrong expected anchor" if len(provider_calls) == 1 else "Before"
        return {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": f"call_edit_{len(provider_calls)}",
                                "type": "function",
                                "function": {
                                    "name": "edit",
                                    "arguments": json.dumps(
                                        {
                                            "summary": "Revise current plan",
                                            "rationale": "Candidate requested the edit.",
                                            "changes": [
                                                {
                                                    "path": "outputs/current-plan.md",
                                                    "base_revision_id": artifact[
                                                        "latest_revision_id"
                                                    ],
                                                    "old_text": old_text,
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
    monkeypatch.setattr(
        get_settings(),
        "model_assistant",
        "gemini/gemini-3.7-flash",
    )
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 201, response.text
    assert response.json()["kind"] == "change_set"
    assert len(provider_calls) == 2
    tool_result = json.loads(provider_calls[1]["messages"][-1]["content"])
    assert tool_result["ok"] is False
    assert tool_result["error_code"] == "edit_text_not_found"
    assert response.json()["changeset"]["status"] == "applied"
    saved = workspace_service.get_artifact(artifact["artifact_id"])["latest_revision"]
    assert saved["revision_id"] != artifact["latest_revision_id"]
    assert saved["content"] == "After"


@pytest.mark.parametrize(
    ("tool_name", "step_limit", "tool_event"),
    (
        ("write", 2, "assistant_changeset_prepare_failed"),
        ("glob", 24, "assistant_workspace_tool_completed"),
    ),
)
def test_assistant_turn_fails_when_tool_errors_exhaust_tool_step_budget(
    client,
    candidate_headers,
    monkeypatch,
    tool_name,
    step_limit,
    tool_event,
):
    session_id = _session()
    artifact = _artifact(session_id)
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the kickoff email.",
    )
    provider_calls = 0

    def assistant_completion(**_kwargs):
        nonlocal provider_calls
        provider_calls += 1
        return {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": f"call_invalid_{tool_name}_{provider_calls}",
                                "type": "function",
                                "function": {
                                    "name": tool_name,
                                    "arguments": json.dumps(
                                        {
                                            "summary": "Revise kickoff email",
                                            "rationale": "Candidate requested the edit.",
                                            "files": [
                                                {
                                                    "path": "outputs/kickoff_email.md",
                                                    "content": "After",
                                                    "base_revision_id": artifact[
                                                        "latest_revision_id"
                                                    ],
                                                    "unexpected": "invalid",
                                                }
                                            ],
                                        } if tool_name == "write" else {"pattern": "/sources/*"}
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
    monkeypatch.setattr(
        "app.services.candidate_workspace_turn.loop.MAX_ASSISTANT_TOOL_STEPS",
        step_limit,
    )
    monkeypatch.setattr(
        get_settings(),
        "model_assistant",
        "gemini/gemini-3.7-flash",
    )
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    assert response.status_code == 409
    assert response.json()["error_code"] == (
        "assistant_turn_tool_step_limit_exceeded"
    )
    assert provider_calls == step_limit
    events = session_repository.list_events(session_id)
    assert len(
        [
            event
            for event in events
            if event["event_type"] == tool_event
        ]
    ) == step_limit
    assert [
        event["payload"]["error_code"]
        for event in events
        if event["event_type"] == "assistant_turn_failed"
    ] == [
        "assistant_turn_tool_step_limit_exceeded"
    ]
