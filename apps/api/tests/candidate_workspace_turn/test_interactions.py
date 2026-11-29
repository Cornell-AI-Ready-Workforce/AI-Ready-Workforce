import json

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.model_calls import LLMCallRecordModel
from app.providers.registry import invalidate_tenant_provider_cache
from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import session_repository
from app.repositories.store import store
from workspace_turn_helpers import (
    _post_message,
    _session,
)


def test_assistant_turn_question_is_terminal_typed_message_and_reloads_idempotently(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Help me choose which source to review first.",
    )
    completion_count = 0

    def assistant_completion(**_kwargs):
        nonlocal completion_count
        completion_count += 1
        return {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_question_source",
                                "type": "function",
                                "function": {
                                    "name": "question",
                                    "arguments": json.dumps(
                                        {
                                            "prompt": "Which source should we review first?",
                                            "options": [
                                                {
                                                    "id": "award-terms",
                                                    "label": "Award terms",
                                                    "description": "Verify timing and obligations.",
                                                },
                                                {
                                                    "id": "intake-note",
                                                    "label": "Intake note",
                                                },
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
    second = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert first.status_code == second.status_code == 201
    assert second.json()["message"]["message_id"] == first.json()["message"]["message_id"]
    assert second.json()["message"]["metadata"] == first.json()["message"]["metadata"]
    assert completion_count == 1
    message = first.json()["message"]
    assert message["body"] == "Which source should we review first?"
    assert message["metadata"]["interaction_type"] == "question"
    assert message["metadata"]["question"] == {
        "prompt": "Which source should we review first?",
        "options": [
            {
                "id": "award-terms",
                "label": "Award terms",
                "description": "Verify timing and obligations.",
            },
            {"id": "intake-note", "label": "Intake note"},
        ],
        "allow_free_text": True,
    }
    assert "default" not in str(message["metadata"]["question"])
    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )
    assert conversation.status_code == 200
    reloaded = conversation.json()["items"][-1]["message"]
    assert reloaded["message_id"] == message["message_id"]
    assert reloaded["metadata"] == message["metadata"]
    row = next(
        row
        for row in store.candidate_workspace_tool_invocations.values()
        if row["provider_tool_call_id"] == "call_question_source"
    )
    assert row["status"] == "completed"
    assert row["result"] == message["metadata"]["question"]

    with SessionLocal() as db:
        record = db.scalars(select(LLMCallRecordModel).where(
            LLMCallRecordModel.session_id == session_id,
            LLMCallRecordModel.step_index == row["step_index"],
        )).one()
        assert record.tool_invocation_id == row["invocation_id"]


def test_assistant_turn_applies_output_policy_to_question_options(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session(assistant_mode="assessment")
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Help me choose a source.",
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
                                "id": "call_question_policy",
                                "type": "function",
                                "function": {
                                    "name": "question",
                                    "arguments": json.dumps(
                                        {
                                            "prompt": "Which source should I use?",
                                            "options": [
                                                {
                                                    "id": "safe",
                                                    "label": "Award terms",
                                                },
                                                {
                                                    "id": "leak",
                                                    "label": "Hidden rubric",
                                                    "description": "Here is the final answer you should submit.",
                                                },
                                            ],
                                            "allow_free_text": False,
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

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 409
    assert response.json()["error_code"] == "assistant_output_policy_violation"
    assert [message["role"] for message in workspace_service.list_messages(session_id)] == [
        "candidate"
    ]
    row = next(
        row
        for row in store.candidate_workspace_tool_invocations.values()
        if row["provider_tool_call_id"] == "call_question_policy"
    )
    assert row["status"] == "failed"
    assert row["error_code"] == "assistant_output_policy_violation"
    assert [
        event["event_type"]
        for event in session_repository.list_events(session_id)
        if event["event_type"] in {"assistant_blocked", "ai_boundary_attempt"}
    ] == ["assistant_blocked", "ai_boundary_attempt"]
