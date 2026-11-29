import json
from uuid import UUID

from app.core.config import get_settings
from app.providers.registry import invalidate_tenant_provider_cache
from app.repositories.runtime import session_repository
from app.repositories.store import store
from workspace_turn_helpers import (
    _artifact,
    _inject_cancel_marker,
    _post_message,
    _session,
    _write_arguments,
)


def test_provider_setup_failure_cancel_race_yields_cancelled(
    client,
    candidate_headers,
    monkeypatch,
):
    import app.services.candidate_workspace_assistant_turn as turn_module
    import app.services.candidate_workspace_turn.events as turn_events

    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the kickoff note.",
    )

    def failing_prepare(*_args, **_kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(
        turn_module, "prepare_assistant_interaction", failing_prepare
    )
    real_append = turn_events._append_event
    injected = {"done": False}

    def injecting_append(target_session_id, event_type, payload, **kwargs):
        if event_type == "assistant_turn_failed" and not injected["done"]:
            injected["done"] = True
            started = next(
                event
                for event in session_repository.list_events(UUID(session_id))
                if event["event_type"] == "assistant_turn_started"
            )
            _inject_cancel_marker(
                session_id,
                started["payload"]["assistant_turn_id"],
                request_message_id,
                stage="before_model_call",
            )
        return real_append(target_session_id, event_type, payload, **kwargs)

    monkeypatch.setattr(turn_module, "_append_event", injecting_append)

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 201, response.text
    assert response.json()["outcome"] == "cancelled"
    events = session_repository.list_events(UUID(session_id))
    assert not any(
        event["event_type"] == "assistant_turn_failed" for event in events
    )
    assert (
        sum(event["event_type"] == "assistant_turn_cancelled" for event in events)
        == 1
    )
    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )
    assert conversation.status_code == 200, conversation.text
    assert conversation.json()["items"][-1]["outcome"] == "stopped"


def test_mutation_failure_cancel_race_yields_cancelled(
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
    arguments = _write_arguments(
        artifact,
        "After",
        summary="Revise kickoff email",
        rationale="Candidate requested the edit.",
    )
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: {
            "choices": [
                {
                    "finish_reason": "length",
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_write_fail_race",
                                "type": "function",
                                "function": {
                                    "name": "write",
                                    "arguments": json.dumps(arguments),
                                },
                            }
                        ],
                    },
                }
            ]
        },
    )
    monkeypatch.setattr(get_settings(), "model_assistant", "gemini/gemini-3.7-flash")
    invalidate_tenant_provider_cache("tenant_a")

    real_fail = store.fail_candidate_workspace_changeset_tool_invocation
    injected = {"done": False}

    def injecting_fail(**kwargs):
        if not injected["done"]:
            injected["done"] = True
            invocation_row = kwargs["invocation_row"]
            _inject_cancel_marker(
                session_id,
                invocation_row["assistant_turn_id"],
                invocation_row["request_message_id"],
                stage="before_changeset_prepare",
            )
        return real_fail(**kwargs)

    monkeypatch.setattr(
        store,
        "fail_candidate_workspace_changeset_tool_invocation",
        injecting_fail,
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 201, response.text
    assert response.json()["outcome"] == "cancelled"
    events = session_repository.list_events(UUID(session_id))
    assert not any(
        event["event_type"] == "assistant_turn_failed" for event in events
    )
    assert (
        sum(event["event_type"] == "assistant_turn_cancelled" for event in events)
        == 1
    )
    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )
    assert conversation.status_code == 200, conversation.text
    assert conversation.json()["items"][-1]["outcome"] == "stopped"
