import json

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.model_calls import LLMCallRecordModel
from app.providers.registry import invalidate_tenant_provider_cache
from app.services.ai_assistant_tools import AssistantToolError, ai_assistant_host
from app.services.candidate_workspace import workspace_service
from app.content.document_compilation import compile_document_v1
from app.content.candidate_workspace_identity import canonical_tool_result
from app.services.candidate_workspace_tool_invocations import (
    CandidateWorkspaceToolInvocationError,
)
from app.repositories.runtime import session_repository
from app.repositories.store import store
from stored_artifacts import stored_artifact
from workspace_turn_helpers import (
    _post_message,
    _session,
)


@pytest.mark.parametrize(
    ("tool_name", "arguments", "error_code", "message"),
    (
        (
            "read",
            {"path": "sources/award-terms.md"},
            "artifact_selector_invalid",
            "Send exactly one of artifact_id or path. Copy it from the Visible workspace JSON. "
            "A path has 1 to 256 characters, no leading slash and no '..' part.",
        ),
        (
            "read",
            {"path": "sources/missing.md"},
            "artifact_not_visible",
            "No visible file has that artifact_id or path. "
            "Copy one from the Visible workspace JSON and read again.",
        ),
        (
            "glob",
            {"pattern": "/sources/*"},
            "glob_pattern_invalid",
            "Send a pattern of 1 to 256 characters with no leading slash and no '..' part.",
        ),
        (
            "grep",
            {"query": "   "},
            "grep_query_invalid",
            "Send a query of 1 to 512 characters that is not only spaces.",
        ),
        (
            "grep",
            {"query": "Kickoff", "path_pattern": "sources/../*"},
            "grep_path_pattern_invalid",
            "Send a path_pattern of 1 to 256 characters with no leading slash "
            "and no '..' part, or leave it out.",
        ),
        (
            "grep",
            {"query": "Kickoff", "max_results": 101},
            "grep_max_results_invalid",
            "Send max_results as a whole number from 1 to 100, or leave it out.",
        ),
    ),
    ids=("read_selectors", "read_not_visible", "glob", "grep_query", "grep_path", "grep_limit"),
)
def test_assistant_turn_returns_recoverable_tool_error_then_reads_and_replies(
    client,
    candidate_headers,
    monkeypatch,
    tool_name,
    arguments,
    error_code,
    message,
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
    if error_code == "artifact_selector_invalid":
        arguments = {**arguments, "artifact_id": source["artifact_id"]}
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "What kickoff date is in the award terms?",
        attached=[source["artifact_id"]],
    )
    calls: list[dict] = []
    contexts = []
    from app.providers.litellm_provider import LiteLLMProvider

    workspace_turn = LiteLLMProvider.workspace_turn

    def capture_context(provider, *args, **kwargs):
        contexts.append(kwargs["context"])
        return workspace_turn(provider, *args, **kwargs)

    monkeypatch.setattr(LiteLLMProvider, "workspace_turn", capture_context)

    def assistant_completion(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return {
                "choices": [{"message": {"content": None, "tool_calls": [{
                    "id": "call_invalid_read_probe",
                    "type": "function",
                    "function": {"name": tool_name, "arguments": json.dumps(arguments)},
                }]}}],
            }
        if len(calls) == 2:
            return {
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_read_award_terms",
                                    "type": "function",
                                    "function": {
                                        "name": "read",
                                        "arguments": json.dumps(
                                            {"artifact_id": source["artifact_id"]}
                                        ),
                                    },
                                }
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
            }
        return {
            "choices": [
                {
                    "message": {
                        "content": "The award terms list August 12 as the kickoff date."
                    }
                }
            ],
            "usage": {"prompt_tokens": 15, "completion_tokens": 9, "total_tokens": 24},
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
    assert response.json()["kind"] == "assistant_message"
    assert response.json()["message"]["body"] == (
        "The award terms list August 12 as the kickoff date."
    )
    assert len(calls) == 3
    assert "Kickoff date: August 12." not in calls[0]["messages"][0]["content"]
    assert "sources/award-terms.md" in calls[0]["messages"][0]["content"]
    error_result = {"ok": False, "error_code": error_code, "message": message}
    assert json.loads(calls[1]["messages"][-1]["content"]) == error_result
    assert calls[2]["messages"][-2]["role"] == "assistant"
    assert calls[2]["messages"][-2]["tool_calls"][0]["id"] == (
        "call_read_award_terms"
    )
    assert calls[2]["messages"][-1]["role"] == "tool"
    assert calls[2]["messages"][-1]["tool_call_id"] == "call_read_award_terms"
    assert "August 12" in calls[2]["messages"][-1]["content"]
    tool_events = [
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"].startswith("assistant_workspace_tool_")
    ]
    assert [event["event_type"] for event in tool_events] == [
        "assistant_workspace_tool_requested",
        "assistant_workspace_tool_completed",
        "assistant_workspace_tool_requested",
        "assistant_workspace_tool_completed",
    ]
    assert {event["payload"]["tool_name"] for event in tool_events} == {tool_name, "read"}
    invocation_rows = [
        row
        for row in store.candidate_workspace_tool_invocations.values()
        if row["assistant_turn_id"]
        == response.json()["message"]["metadata"]["assistant_turn_id"]
    ]
    invocation_rows.sort(key=lambda row: row["step_index"])
    assert len(invocation_rows) == 2
    assert all(row["status"] == "completed" for row in invocation_rows)
    assert invocation_rows[0]["result"] == error_result
    assert invocation_rows[1]["result"]["artifact_id"] == source["artifact_id"]
    turn_id = invocation_rows[0]["assistant_turn_id"]
    assert [context.assistant_turn_id for context in contexts] == [turn_id] * 3
    assert [context.request_message_id for context in contexts] == [request_message_id] * 3
    assert [context.step_index for context in contexts] == [0, 1, 2]
    with SessionLocal() as db:
        records = db.scalars(select(LLMCallRecordModel).where(
            LLMCallRecordModel.session_id == session_id,
        ).order_by(LLMCallRecordModel.step_index)).all()
        assert len(records) == 3
        assert [row.assistant_turn_id for row in records] == [turn_id] * 3
        assert [row.request_message_id for row in records] == [request_message_id] * 3
        assert [row.step_index for row in records] == [0, 1, 2]
        assert [row.tool_invocation_id for row in records] == [
            invocation_rows[0]["invocation_id"], invocation_rows[1]["invocation_id"], None,
        ]
    replay = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    assert replay.status_code == 201
    assert replay.json() == response.json()
    assert len(calls) == 3


def test_assistant_turn_continues_after_oversized_document_read(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    document = compile_document_v1(
        "# Working Session Plan\n\n"
        + "\n".join(
            f"- Planning block {index}: " + ("cross-site coordination 🙂 " * 24)
            for index in range(180)
        ),
        presentation_type="document",
        material_id="production-shaped-working-session-plan",
    )
    source = stored_artifact(
        session_id=session_id,
        artifact_type="document",
        title="Working Session Plan",
        content=document,
        created_by_actor="candidate",
        metadata={"path": "outputs/working_session_plan.md"},
    )
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Review the current Working Session Plan.",
    )
    calls: list[dict] = []

    def assistant_completion(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return {
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_read_working_session_plan",
                                    "type": "function",
                                    "function": {
                                        "name": "read",
                                        "arguments": json.dumps(
                                            {"artifact_id": source["artifact_id"]}
                                        ),
                                    },
                                }
                            ],
                        }
                    }
                ]
            }
        result = json.loads(kwargs["messages"][-1]["content"])
        assert result["truncated"] is True
        assert set(result["truncation"]) == {
            "content_bytes_returned",
            "content_bytes_total",
            "notice",
        }
        assert 32_000 < len(canonical_tool_result(result).encode("utf-8")) <= 64_000
        return {
            "choices": [
                {"message": {"content": "The plan is available for review."}}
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

    assert response.status_code == 201, response.text
    assert len(calls) == 2
    assert not any(
        event["event_type"] == "assistant_workspace_tool_failed"
        for event in session_repository.list_events(session_id)
    )


def test_assistant_turn_keeps_grep_results_within_32000_bytes(client, candidate_headers, monkeypatch):
    session_id = _session()
    path = "sources/award-terms.md"
    lines = [f"Kickoff {index:02d} " + ("é" * 225) for index in range(90)]
    source = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="source_material",
        title="Award terms.md",
        content="\n".join(lines),
        created_by_actor="system",
        status="source",
        metadata={"path": path},
    )
    matches = [
        {"artifact_id": source["artifact_id"], "line": line, "line_number": number, "path": path}
        for number, line in enumerate(lines, start=1)
    ]
    assert 32_000 < len(canonical_tool_result({"matches": matches}).encode("utf-8")) < 64_000
    request_message_id = _post_message(
        client, candidate_headers, session_id, "What kickoff date is in the award terms?",
        attached=[source["artifact_id"]],
    )
    calls = []

    def assistant_completion(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return {"choices": [{"message": {"content": None, "tool_calls": [{
                "id": "call_grep_award_terms",
                "type": "function",
                "function": {"name": "grep", "arguments": json.dumps({
                    "query": "Kickoff", "path_pattern": path, "max_results": 90,
                })},
            }]}}]}
        return {"choices": [{"message": {"content": "The plan is available for review."}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", assistant_completion)
    invalidate_tenant_provider_cache("tenant_a")
    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 201, response.text
    assert len(calls) == 2
    tool_message = calls[1]["messages"][-1]
    assert tool_message["role"] == "tool"
    assert tool_message["tool_call_id"] == "call_grep_award_terms"
    content = tool_message["content"]
    assert len(content.encode("utf-8")) <= 32_000
    result = json.loads(content)
    assert result["truncated"] is True
    kept = result["matches"]
    assert 0 < len(kept) < len(matches)
    assert kept == matches[:len(kept)]


@pytest.mark.parametrize(
    ("tool_error", "error_code"),
    (
        (None, "assistant_workspace_tool_result_too_large"),
        (AssistantToolError("session_not_found"), "session_not_found"),
        (AssistantToolError("tool_not_allowed:glob"), "tool_not_allowed"),
        (CandidateWorkspaceToolInvocationError("artifact_selector_invalid"), "artifact_selector_invalid"),
    ),
    ids=("oversized", "session_not_found", "tool_not_allowed", "invocation_error"),
)
def test_assistant_turn_keeps_nonrecoverable_tool_failures_fatal(
    client,
    candidate_headers,
    monkeypatch,
    tool_error,
    error_code,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "List the workspace artifacts.",
    )

    def assistant_completion(**_kwargs):
        return {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_glob_oversized",
                                "type": "function",
                                "function": {
                                    "name": "glob",
                                    "arguments": json.dumps({"pattern": "**/*"}),
                                },
                            }
                        ],
                    }
                }
            ]
        }

    original_handle_tool_call = ai_assistant_host.handle_tool_call

    def oversized_glob_result(*, session_id, tool_name, arguments, **kwargs):
        if tool_name == "glob":
            if tool_error is not None:
                raise tool_error
            return {"matches": [], "unexpected_payload": "x" * 33_000}
        return original_handle_tool_call(
            session_id=session_id,
            tool_name=tool_name,
            arguments=arguments,
            **kwargs,
        )

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        assistant_completion,
    )
    monkeypatch.setattr(
        ai_assistant_host,
        "handle_tool_call",
        oversized_glob_result,
    )
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 409
    assert response.json()["error_code"] == error_code
    failed = [
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "assistant_workspace_tool_failed"
    ]
    assert failed[-1]["payload"]["error_code"] == error_code
    rows = [row for row in store.candidate_workspace_tool_invocations.values()
            if row["session_id"] == session_id]
    assert len(rows) == 1
    assert rows[0]["status"] == "failed"
    assert rows[0]["error_code"] == error_code
