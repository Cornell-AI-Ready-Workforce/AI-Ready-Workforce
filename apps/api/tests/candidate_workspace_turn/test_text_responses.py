import json
from uuid import UUID

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.model_calls import LLMCallRecordModel
from app.providers.registry import invalidate_tenant_provider_cache
from app.services.candidate_workspace import workspace_service
from app.services.context_injection import list_context_traces
from app.repositories.runtime import session_repository
from app.repositories.store import store
from workspace_turn_helpers import (
    _post_message,
    _session,
)


def test_assistant_turn_persists_discussion_text_from_existing_candidate_message(
    docker_executor_backend,
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "What should I verify before revising the kickoff email?",
    )
    captured: dict = {}

    def assistant_completion(**kwargs):
        captured.update(kwargs)
        return {
            "choices": [
                {
                    "message": {
                        "content": "Verify the award terms and kickoff date against the visible sources first."
                    }
                }
            ],
            "usage": {"prompt_tokens": 8, "completion_tokens": 9, "total_tokens": 17},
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
    payload = response.json()
    assert payload["kind"] == "assistant_message"
    assert payload["message"]["role"] == "assistant"
    assert payload["message"]["body"].startswith("Verify the award terms")
    assert payload["message"]["metadata"]["request_message_id"] == request_message_id
    assert payload["message"]["metadata"]["assistant_turn_id"]
    assert payload["message"]["metadata"]["response_class"] == "factual_or_check"
    assert payload["message"]["metadata"]["response_word_budget"] == 100
    assert payload["message"]["metadata"]["response_word_count"] == 12
    assert "response_budget_compliant" not in payload["message"]["metadata"]
    assert "counts as factual_or_check" in captured["messages"][0]["content"]
    assert [tool["function"]["name"] for tool in captured["tools"]] == [
        "read",
        "glob",
        "grep",
        "question",
        "shell",
        "patch",
    ]
    assert "tool_choice" not in captured
    assert captured["parallel_tool_calls"] is False
    question_schema = captured["tools"][3]["function"]["parameters"]
    assert question_schema["required"] == [
        "prompt",
        "options",
        "allow_free_text",
    ]
    assert "default" not in question_schema["properties"]
    assert all("default" not in field for field in question_schema["properties"].values())
    assert "request_message_id" not in str(captured["tools"])

    messages = workspace_service.list_messages(session_id)
    assert [message["role"] for message in messages] == ["candidate", "assistant"]
    assert messages[-1]["message_id"] == payload["message"]["message_id"]
    canonical = [
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "assistant_message"
    ]
    assert len(canonical) == 1
    assert (
        canonical[0]["payload"]["policy_decision_code"]
        == "allowed_ai_assisted_verification"
    )
    assert canonical[0]["payload"]["message"].startswith("What should I verify")
    assert canonical[0]["payload"]["reply"].startswith("Verify the award terms")
    traces = list_context_traces(UUID(session_id))
    assert len(traces) == 1
    assert traces[0].agent_type == "assistant"
    assert traces[0].mode == "assessment_ai_assisted"
    audits = [
        row
        for row in store.audit_logs
        if row.get("action") == "assistant_message"
        and row.get("resource_id") == session_id
    ]
    assert len(audits) == 1
    assert audits[0]["metadata"]["policy_decision_code"] == (
        "allowed_ai_assisted_verification"
    )


@pytest.mark.parametrize(
    ("first_part", "continuation", "expected_reply"),
    (
        (
            "Verify the award terms",
            " and confirm the kickoff date.",
            "Verify the award terms and confirm the kickoff date.",
        ),
        (
            " \tVerify the award terms. \n",
            "Confirm the kickoff date.",
            "Verify the award terms. \nConfirm the kickoff date.",
        ),
    ),
)
def test_assistant_turn_continues_once_after_length_finish(
    client,
    candidate_headers,
    monkeypatch,
    first_part,
    continuation,
    expected_reply,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Give me the complete verification checklist.",
    )
    calls: list[dict] = []

    def assistant_completion(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return {
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"content": first_part},
                    }
                ]
            }
        return {
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"content": continuation},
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
    assert response.json()["message"]["body"] == expected_reply
    assert len(calls) == 2
    assert [call["max_tokens"] for call in calls] == [65536, 65536]
    assert calls[1]["messages"][-2] == {
        "role": "assistant",
        "content": first_part.lstrip(),
    }
    assert calls[1]["messages"][-1]["role"] == "user"
    assert "continue exactly where" in calls[1]["messages"][-1]["content"].lower()
    with SessionLocal() as db:
        call_records = db.execute(
            select(LLMCallRecordModel)
            .where(LLMCallRecordModel.session_id == session_id)
            .order_by(LLMCallRecordModel.created_at)
        ).scalars().all()
    assert [record.finish_reason for record in call_records] == ["length", "stop"]
    assert [record.step_index for record in call_records] == [0, 0]
    assert [record.request_message_id for record in call_records] == [request_message_id, request_message_id]
    assert all(record.assistant_turn_id == response.json()["message"]["metadata"]["assistant_turn_id"] for record in call_records)
    assert all(record.tool_invocation_id is None for record in call_records)
    assert [message["role"] for message in workspace_service.list_messages(session_id)] == [
        "candidate",
        "assistant",
    ]


def test_assistant_turn_marks_reply_when_continuation_also_reaches_length(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Give me the complete verification checklist.",
    )
    calls: list[dict] = []

    def assistant_completion(**kwargs):
        calls.append(kwargs)
        content = "Verify the award terms" if len(calls) == 1 else " and kickoff date."
        return {
            "choices": [
                {
                    "finish_reason": "length",
                    "message": {"content": content},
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
    assert response.json()["message"]["body"] == (
        "Verify the award terms and kickoff date.\n"
        "[Response truncated — ask me to continue.]"
    )
    assert len(calls) == 2
    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )
    serialized_conversation = json.dumps(conversation.json())
    assert "Continue exactly where you stopped" not in serialized_conversation


def test_assistant_turn_sanitizes_continuation_provider_failure(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Give me the complete verification checklist.",
    )
    completion_count = 0

    def assistant_completion(**_kwargs):
        nonlocal completion_count
        completion_count += 1
        if completion_count == 1:
            return {
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"content": "Verify the award terms"},
                    }
                ]
            }
        raise TimeoutError("sensitive continuation provider detail")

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

    assert first.status_code == second.status_code == 503
    assert first.json()["error_code"] == "assistant_turn_provider_unavailable"
    assert second.json()["error_code"] == "assistant_turn_provider_unavailable"
    assert "sensitive continuation provider detail" not in str(first.json())
    assert "sensitive continuation provider detail" not in str(
        session_repository.list_events(session_id)
    )
    assert completion_count == 2
