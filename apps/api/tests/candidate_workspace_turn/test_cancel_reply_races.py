import json
from uuid import UUID

from app.providers.registry import invalidate_tenant_provider_cache
from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import session_repository
from workspace_turn_helpers import (
    _inject_cancel_marker,
    _post_message,
    _session,
)


def test_assistant_turn_cancel_injected_before_reply_persist_discards_reply(
    client,
    candidate_headers,
    monkeypatch,
):
    import app.services.assistant as assistant
    import app.services.candidate_workspace_turn.replies as turn_replies

    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the kickoff note.",
    )
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: {
            "choices": [{"message": {"content": "Draft ready."}}]
        },
    )
    invalidate_tenant_provider_cache("tenant_a")

    real_govern = assistant.govern_assistant_text

    def injecting_govern(content, *, mode, assistant_persona=None):
        started = next(
            event
            for event in session_repository.list_events(UUID(session_id))
            if event["event_type"] == "assistant_turn_started"
        )
        turn_id = started["payload"]["assistant_turn_id"]
        session_repository.append_events(
            UUID(session_id),
            [
                {
                    "event_type": "assistant_turn_cancelled",
                    "producer_event_id": f"assistant-turn-cancelled:{turn_id}",
                    "payload": {
                        "assistant_turn_id": turn_id,
                        "request_message_id": request_message_id,
                        "cancelled_at": "2026-09-02T00:00:00+00:00",
                        "stage": "before_reply_persist",
                    },
                }
            ],
            producer="assistant",
        )
        return real_govern(content, mode=mode, assistant_persona=assistant_persona)

    monkeypatch.setattr(turn_replies, "govern_assistant_text", injecting_govern)

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 201, response.text
    assert response.json()["outcome"] == "cancelled"
    events = session_repository.list_events(UUID(session_id))
    assert not any(
        event["event_type"] == "assistant_turn_completed" for event in events
    )
    assert sum(
        event["event_type"] == "assistant_turn_cancelled" for event in events
    ) == 1
    assert [
        message["role"] for message in workspace_service.list_messages(session_id)
    ] == ["candidate"]


def test_completed_event_refused_when_cancel_marker_written_during_finalize(
    client,
    candidate_headers,
    monkeypatch,
):
    import app.services.assistant_interaction as assistant_interaction
    import app.services.candidate_workspace_turn.replies as turn_replies

    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the kickoff note.",
    )
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: {
            "choices": [{"message": {"content": "Draft ready."}}]
        },
    )
    invalidate_tenant_provider_cache("tenant_a")

    real_record = assistant_interaction.record_assistant_text_outcome

    def injecting_record(prepared, outcome, **kwargs):
        started = next(
            event
            for event in session_repository.list_events(UUID(session_id))
            if event["event_type"] == "assistant_turn_started"
        )
        turn_id = started["payload"]["assistant_turn_id"]
        session_repository.append_events(
            UUID(session_id),
            [
                {
                    "event_type": "assistant_turn_cancelled",
                    "producer_event_id": f"assistant-turn-cancelled:{turn_id}",
                    "payload": {
                        "assistant_turn_id": turn_id,
                        "request_message_id": request_message_id,
                        "cancelled_at": "2026-09-02T00:00:00+00:00",
                        "stage": "before_reply_persist",
                    },
                }
            ],
            producer="assistant",
        )
        return real_record(prepared, outcome, **kwargs)

    monkeypatch.setattr(
        turn_replies, "record_assistant_text_outcome", injecting_record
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
        event["event_type"] == "assistant_turn_completed" for event in events
    )
    assert sum(
        event["event_type"] == "assistant_turn_cancelled" for event in events
    ) == 1
    # A cancel committed just before the final reply persists rolls the whole
    # reply back: no assistant evidence, no message row, no appended event.
    assert not any(event["event_type"] == "assistant_message" for event in events)
    assert not any(
        event["event_type"] == "workspace_message_appended"
        and event["payload"].get("role") == "assistant"
        for event in events
    )
    assert [
        message["role"] for message in workspace_service.list_messages(session_id)
    ] == ["candidate"]
    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )
    assert conversation.status_code == 200, conversation.text
    assert [(item["kind"], item.get("outcome")) for item in conversation.json()["items"]] == [
        ("message", None),
        ("assistant_turn", "stopped"),
    ]


def test_question_completion_cancel_race_yields_single_cancelled_terminal(
    client,
    candidate_headers,
    monkeypatch,
):
    import app.services.assistant_interaction as assistant_interaction
    import app.services.candidate_workspace_turn.replies as turn_replies

    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Help me choose which source to review first.",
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
                                "id": "call_question_race",
                                "type": "function",
                                "function": {
                                    "name": "question",
                                    "arguments": json.dumps(
                                        {
                                            "prompt": "Which source first?",
                                            "options": [
                                                {"id": "a", "label": "Award terms"},
                                                {"id": "b", "label": "Intake note"},
                                            ],
                                            "allow_free_text": True,
                                        }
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

    real_record = assistant_interaction.record_assistant_text_outcome
    injected = {"done": False}

    def injecting_record(prepared, outcome, **kwargs):
        # Commit the cancel marker BEFORE the reply persists so the atomic
        # completion's guard re-reads it under the session lock and vetoes the
        # whole reply, rather than after (which would let it commit first).
        if not injected["done"]:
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
                stage="before_reply_persist",
            )
        return real_record(prepared, outcome, **kwargs)

    monkeypatch.setattr(
        turn_replies, "record_assistant_text_outcome", injecting_record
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
        event["event_type"] == "assistant_turn_completed" for event in events
    )
    assert (
        sum(event["event_type"] == "assistant_turn_cancelled" for event in events)
        == 1
    )
    # The vetoed question reply leaves no assistant evidence, message row, or
    # appended event behind.
    assert not any(event["event_type"] == "assistant_message" for event in events)
    assert not any(
        event["event_type"] == "workspace_message_appended"
        and event["payload"].get("role") == "assistant"
        for event in events
    )
    assert [
        message["role"] for message in workspace_service.list_messages(session_id)
    ] == ["candidate"]
    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )
    assert conversation.status_code == 200, conversation.text
    assert [(item["kind"], item.get("outcome")) for item in conversation.json()["items"]] == [
        ("message", None),
        ("assistant_turn", "stopped"),
    ]


def test_immediate_reply_cancel_race_discards_reply(
    client,
    candidate_headers,
    monkeypatch,
):
    import app.services.assistant_interaction as interaction_module, app.services.assistant_interaction as assistant_interaction
    import app.services.candidate_workspace_assistant_turn as turn_module
    from app.schemas.sessions import AssistantResponse
    from app.services.assistant import (
        AssistantReplyOutcome,
        PreparedAssistantReply,
    )

    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Which codebook field applies here?",
    )

    real_prepare = interaction_module.prepare_assistant_reply

    def immediate_prepare(message, context, **kwargs):
        prepared = real_prepare(message, context, **kwargs)
        return PreparedAssistantReply(
            mode=prepared.mode,
            policy_version=prepared.policy_version,
            provider=None,
            prompt=None,
            llm_context=None,
            immediate_outcome=AssistantReplyOutcome(
                response=AssistantResponse(
                    allowed=True,
                    response="Use the response_id field.",
                    policy_reason="ai_assisted_codebook_guidance_allowed",
                    policy_decision_code="allowed_ai_assisted_codebook_guidance",
                    policy_version=prepared.policy_version,
                    blocked_rule_id=None,
                )
            ),
        )

    monkeypatch.setattr(
        interaction_module, "prepare_assistant_reply", immediate_prepare
    )

    real_record = assistant_interaction.record_assistant_text_outcome
    injected = {"done": False}

    def injecting_record(prepared, outcome, **kwargs):
        if not injected["done"]:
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
                stage="before_reply_persist",
            )
        return real_record(prepared, outcome, **kwargs)

    monkeypatch.setattr(
        turn_module, "record_assistant_text_outcome", injecting_record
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
        event["event_type"] == "assistant_turn_completed" for event in events
    )
    assert (
        sum(event["event_type"] == "assistant_turn_cancelled" for event in events)
        == 1
    )
    assert not any(event["event_type"] == "assistant_message" for event in events)
    assert not any(
        event["event_type"] == "workspace_message_appended"
        and event["payload"].get("role") == "assistant"
        for event in events
    )
    assert [
        message["role"] for message in workspace_service.list_messages(session_id)
    ] == ["candidate"]
    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )
    assert conversation.status_code == 200, conversation.text
    assert [(item["kind"], item.get("outcome")) for item in conversation.json()["items"]] == [
        ("message", None),
        ("assistant_turn", "stopped"),
    ]
