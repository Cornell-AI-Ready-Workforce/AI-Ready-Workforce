import json
from datetime import datetime, timedelta, timezone
import hashlib
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.model_calls import LLMCallRecordModel
from app.providers.registry import invalidate_tenant_provider_cache
from app.services.ai_assistant_tools import ai_assistant_host
from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import session_repository
from app.repositories.store import store
from workspace_turn_helpers import (
    _artifact,
    _patch_arguments,
    _post_message,
    _session,
)


@pytest.mark.parametrize("tool_name", ["read", "todo"])
def test_assistant_turn_replays_stale_completed_tool_without_reexecuting_it(
    client,
    candidate_headers,
    monkeypatch,
    tool_name,
):
    session_id = _session()
    source = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="source_material",
        title="Award terms.md",
        content="Kickoff date: August 12.",
        created_by_actor="system",
        status="source",
        metadata={"path": "sources/award-terms.md"},
    )
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "What kickoff date is in the award terms?",
    )
    turn_id = str(
        uuid5(
            NAMESPACE_URL,
            f"aiw:candidate-workspace-assistant-turn:{session_id}:{request_message_id}",
        )
    )
    invocation_id = str(
        uuid5(
            NAMESPACE_URL,
            f"aiw:candidate-workspace-assistant-tool:{turn_id}:0",
        )
    )
    arguments = {"artifact_id": source["artifact_id"]}
    result = {
        "artifact_id": source["artifact_id"],
        "artifact_type": source["artifact_type"],
        "content": "Kickoff date: August 12.",
        "path": "sources/award-terms.md",
        "revision_id": source["latest_revision_id"],
        "status": "source",
        "title": "Award terms.md",
    }
    if tool_name == "todo":
        # An older row's arguments and result need not match the retired schema.
        arguments = {"items": [{"content": "Review the award terms", "status": "pending"}]}
        result = {"items": [{"content": "Review the award terms", "status": "completed"}]}
    call_id = f"call_{tool_name}_award_terms"
    result_json = json.dumps(
        result,
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    stale_at = datetime.now(timezone.utc) - timedelta(minutes=9)
    store.candidate_workspace_tool_invocations[invocation_id] = {
        "invocation_id": invocation_id,
        "tenant_id": "tenant_a",
        "session_id": session_id,
        "assistant_turn_id": turn_id,
        "request_message_id": request_message_id,
        "step_index": 0,
        "provider_tool_call_id": call_id,
        "tool_name": tool_name,
        "arguments": arguments,
        "status": "completed",
        "result": result,
        "result_sha256": hashlib.sha256(result_json.encode("utf-8")).hexdigest(),
        "error_code": None,
        "created_at": stale_at,
        "updated_at": stale_at,
        "completed_at": stale_at,
    }
    base_payload = {
        "actor_type": "assistant",
        "assistant_turn_id": turn_id,
        "request_message_id": request_message_id,
    }
    session_repository.append_events(
        UUID(session_id),
        [
            {
                "event_type": "assistant_turn_started",
                "payload": {**base_payload, "candidate_id": "candidate_1"},
                "occurred_at": stale_at,
                "producer_event_id": f"assistant-turn-start:{turn_id}",
            },
            {
                "event_type": "assistant_workspace_tool_requested",
                "payload": {
                    **base_payload,
                    "assistant_tool_invocation_id": invocation_id,
                    "provider_tool_call_id": call_id,
                    "step_index": 0,
                    "tool_name": tool_name,
                },
                "occurred_at": stale_at,
                "producer_event_id": (
                    f"assistant-turn-tool-requested:{turn_id}:0"
                ),
            },
            {
                "event_type": "assistant_workspace_tool_completed",
                "payload": {
                    **base_payload,
                    "assistant_tool_invocation_id": invocation_id,
                    "provider_tool_call_id": call_id,
                    "step_index": 0,
                    "tool_name": tool_name,
                    "result_bytes": len(result_json.encode("utf-8")),
                    "result_sha256": hashlib.sha256(
                        result_json.encode("utf-8")
                    ).hexdigest(),
                },
                "occurred_at": stale_at,
                "producer_event_id": (
                    f"assistant-turn-tool-completed:{turn_id}:0"
                ),
            },
        ],
        producer="assistant",
    )
    from app.providers.llm_call_context import LLMCallContext
    from app.db.llm_call_records import record_llm_call

    record_llm_call(
        agent_type="assistant", provider="test", model_id_called="test", model_id_served="test",
        context=LLMCallContext(tenant_id="tenant_a", purpose="candidate_assistant", session_id=session_id,
            assistant_turn_id=turn_id, request_message_id=request_message_id, step_index=0),
        request_fingerprint="a" * 64, request_params={}, raw_response_body="{}", latency_ms=1,
    )
    calls: list[dict] = []

    def assistant_completion(**kwargs):
        calls.append(kwargs)
        return {
            "choices": [
                {
                    "message": {
                        "content": "The award terms list August 12 as the kickoff date."
                    }
                }
            ]
        }

    original_handle_tool_call = ai_assistant_host.handle_tool_call

    def guarded_handle_tool_call(**kwargs):
        assert kwargs["tool_name"] != tool_name, "completed tool must be replayed"
        return original_handle_tool_call(**kwargs)

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        assistant_completion,
    )
    monkeypatch.setattr(ai_assistant_host, "handle_tool_call", guarded_handle_tool_call)
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 201, response.text
    assert response.json()["kind"] == "assistant_message"
    assert len(calls) == 1
    replayed_call = calls[0]["messages"][-2]["tool_calls"][0]
    assert replayed_call["id"] == calls[0]["messages"][-1]["tool_call_id"] == call_id
    assert replayed_call["function"]["name"] == tool_name
    assert json.loads(replayed_call["function"]["arguments"]) == arguments
    assert json.loads(calls[0]["messages"][-1]["content"]) == result
    assert any(
        event["event_type"] == "assistant_turn_resume_claimed"
        for event in session_repository.list_events(UUID(session_id))
    )

    with SessionLocal() as db:
        record = db.scalars(select(LLMCallRecordModel).where(
            LLMCallRecordModel.session_id == session_id, LLMCallRecordModel.step_index == 0,
        )).one()
        assert record.tool_invocation_id == invocation_id


def test_assistant_turn_resumes_stale_requested_patch_without_provider_replay(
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
    turn_id = str(
        uuid5(
            NAMESPACE_URL,
            f"aiw:candidate-workspace-assistant-turn:{session_id}:{request_message_id}",
        )
    )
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
    stale_at = datetime.now(timezone.utc) - timedelta(minutes=9)
    store.candidate_workspace_tool_invocations[invocation_id] = {
        "invocation_id": invocation_id,
        "tenant_id": "tenant_a",
        "session_id": session_id,
        "assistant_turn_id": turn_id,
        "request_message_id": request_message_id,
        "step_index": 0,
        "provider_tool_call_id": "call_patch_resume",
        "tool_name": "patch",
        "arguments": arguments,
        "status": "requested",
        "result": None,
        "result_sha256": None,
        "error_code": None,
        "created_at": stale_at,
        "updated_at": stale_at,
        "completed_at": None,
    }
    base_payload = {
        "actor_type": "assistant",
        "assistant_turn_id": turn_id,
        "request_message_id": request_message_id,
    }
    session_repository.append_events(
        UUID(session_id),
        [
            {
                "event_type": "assistant_turn_started",
                "payload": {**base_payload, "candidate_id": "candidate_1"},
                "occurred_at": stale_at,
                "producer_event_id": f"assistant-turn-start:{turn_id}",
            },
            {
                "event_type": "assistant_workspace_tool_requested",
                "payload": {
                    **base_payload,
                    "assistant_tool_invocation_id": invocation_id,
                    "provider_tool_call_id": "call_patch_resume",
                    "step_index": 0,
                    "tool_name": "patch",
                },
                "occurred_at": stale_at,
                "producer_event_id": (
                    f"assistant-turn-tool-requested:{turn_id}:0"
                ),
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

    recovered = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    replay = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert recovered.status_code == replay.status_code == 201
    assert recovered.json()["kind"] == "change_set"
    assert replay.json()["changeset"]["changeset_id"] == recovered.json()[
        "changeset"
    ]["changeset_id"]
    assert store.candidate_workspace_tool_invocations[invocation_id][
        "status"
    ] == "completed"
    assert len(
        [
            event
            for event in session_repository.list_events(session_id)
            if event["event_type"] == "changeset_created"
        ]
    ) == 1
