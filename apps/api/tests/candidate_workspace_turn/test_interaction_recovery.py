import json

import pytest

from app.providers.contracts import AssistantTurnToolCallProviderOutput
from app.providers.litellm_provider import LiteLLMProvider
from app.providers.registry import invalidate_tenant_provider_cache
from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import session_repository
from app.repositories.store import store
from workspace_turn_helpers import (
    _artifact,
    _post_message,
    _session,
)


@pytest.mark.parametrize("tool_name", ["todo", "unknown_tool"])
@pytest.mark.parametrize("typed_output", [False, True], ids=["litellm_wire", "typed_output"])
def test_assistant_turn_rejects_unoffered_tool(client, candidate_headers, monkeypatch, tool_name, typed_output):
    session_id = _session()
    request_message_id = _post_message(client, candidate_headers, session_id, "Review the evidence.")
    arguments = {"items": [{"id": "one", "label": "Inspect", "status": "pending"}]}

    if typed_output:
        def workspace_turn(provider, _prompt, **_kwargs):
            return AssistantTurnToolCallProviderOutput(
                kind="tool_call", tool_name=tool_name, arguments=arguments, tool_call_id="call_unoffered",
                model=provider.model, provider="litellm", latency_ms=0,
            )

        monkeypatch.setattr(LiteLLMProvider, "workspace_turn", workspace_turn)
    else:
        def completion(**_kwargs):
            return {"choices": [{"message": {"tool_calls": [{
                "id": "call_unoffered", "type": "function",
                "function": {"name": tool_name, "arguments": json.dumps(arguments)},
            }]}}]}

        monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == (409 if typed_output else 503), response.text
    error_code = "assistant_turn_tool_not_allowed" if typed_output else "assistant_turn_provider_unavailable"
    assert response.json()["error_code"] == error_code
    events = session_repository.list_events(session_id)
    assert [event["payload"]["error_code"] for event in events if event["event_type"] == "assistant_turn_failed"] == [
        error_code,
    ]
    assert not store.candidate_workspace_tool_invocations.values_where(tenant_id="tenant_a", session_id=session_id)


@pytest.mark.parametrize('arguments', [
    pytest.param({'prompt': ' ', 'options': [{'id': 'one', 'label': 'One'}, {'id': 'two', 'label': 'Two'}], 'allow_free_text': False}, id='arguments0'),
    pytest.param({'prompt': 'Choose one', 'options': [{'id': 'one', 'label': 'One'}], 'allow_free_text': False}, id='arguments1'),
    pytest.param({'prompt': 'Choose one', 'options': [{'id': str(index), 'label': f'Option {index}'} for index in range(4)], 'allow_free_text': False}, id='arguments2'),
    pytest.param({'prompt': 'Choose one', 'options': [{'id': 'one', 'label': 'One'}, {'id': 'two', 'label': 'Two'}], 'allow_free_text': False, 'default_option_id': 'one'}, id='arguments9'),
])
def test_assistant_turn_returns_invalid_question_then_recovers_and_replays(
    client, candidate_headers, monkeypatch, arguments,
):
    session_id = _session()
    artifact = _artifact(session_id)
    request_message_id = _post_message(client, candidate_headers, session_id, "Help me choose.")
    calls = []

    def assistant_completion(**kwargs):
        calls.append(kwargs)
        payload = arguments if len(calls) == 1 else {
            "prompt": "Choose one",
            "options": [{"id": "one", "label": "One"}, {"id": "two", "label": "Two"}],
            "allow_free_text": False,
        }
        return {"choices": [{"message": {"content": None, "tool_calls": [{
            "id": f"call_question_{len(calls)}", "type": "function",
            "function": {"name": "question", "arguments": json.dumps(payload)},
        }]}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", assistant_completion)
    invalidate_tenant_provider_cache("tenant_a")
    first = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    replay = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    assert first.status_code == replay.status_code == 201, first.text
    assert first.json() == replay.json()
    assert len(calls) == 2
    assert json.loads(calls[1]["messages"][-1]["content"]) == {
        "ok": False, "error_code": "assistant_question_invalid",
        "message": "The question call did not apply. Send only prompt, options and allow_free_text: a prompt with text, two or three options, and allow_free_text as true or false. Each option has a unique id with text and a label with text, and may have a description with text. Add no other keys.",
    }
    assert [message["role"] for message in workspace_service.list_messages(session_id)] == ["candidate", "assistant"]
    assert first.json()["message"]["metadata"]["question"]["prompt"] == "Choose one"
    assert workspace_service.get_artifact(artifact["artifact_id"])["latest_revision"] == artifact["latest_revision"]
    row = next(row for row in store.candidate_workspace_tool_invocations.values()
               if row["provider_tool_call_id"] == "call_question_1")
    assert row["status"] == "completed"
    assert row["result"]["error_code"] == "assistant_question_invalid"


def test_assistant_turn_supports_deep_read_sequences_before_replying(
    client,
    candidate_headers,
    monkeypatch,
):
    """Gemini 3.7 Flash reads the workspace before drafting, and the pilot
    package carries 10+ source files: a step cap of 8 turned a fully
    productive read/probe sequence into assistant_turn_tool_step_limit_
    exceeded on every drafting request (ws19-rebench field hit — the
    candidate-facing assistant 409'd mid-attempt). The cap must admit at
    least a dozen reads plus the reply."""
    session_id = _session()
    artifact = _artifact(session_id)
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the plan from the sources.",
    )
    calls = {"n": 0}

    def staged_completion(**kwargs):
        calls["n"] += 1
        if calls["n"] <= 12:
            return {
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": f"call_read_{calls['n']}",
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
        return {
            "choices": [
                {"message": {"content": "Here is the plan summary.", "tool_calls": []}}
            ]
        }

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        staged_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 201
    assert response.json()["kind"] == "assistant_message"
