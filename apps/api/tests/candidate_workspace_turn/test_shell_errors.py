import json

import pytest

from app.providers.registry import invalidate_tenant_provider_cache
from app.repositories.runtime import session_repository
from app.repositories.store import store
from app.services import ai_assistant_tools
from app.services.session_executor import DockerSessionExecutor, LocalSubprocessSessionExecutor
from workspace_turn_helpers import _post_message, _session


@pytest.fixture
def post_shell_turn(client, candidate_headers, docker_executor_backend, monkeypatch):
    def post(command):
        session_id = _session()
        request_id = _post_message(client, candidate_headers, session_id, "Test shell")
        calls: list[dict] = []

        def completion(**kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                message = {
                    "content": None,
                    "tool_calls": [{
                        "id": "call_shell",
                        "type": "function",
                        "function": {
                            "name": "shell",
                            "arguments": json.dumps({"command": command}),
                        },
                    }],
                }
            else:
                message = {"content": "OK."}
            return {"choices": [{"message": message}]}

        monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
        invalidate_tenant_provider_cache("tenant_a")
        response = client.post(
            f"/v1/sessions/{session_id}/workspace/assistant/turn",
            headers=candidate_headers,
            json={"request_message_id": request_id},
        )
        rows = [
            row for row in store.candidate_workspace_tool_invocations.values()
            if row["session_id"] == session_id
        ]
        assert len(rows) == 1
        assert rows[0]["tool_name"] == "shell"
        events = [
            event["event_type"] for event in session_repository.list_events(session_id)
            if event["event_type"].startswith("assistant_workspace_tool_")
            or (event["event_type"] == "assistant_context_read" and event["payload"].get("tool") == "shell")
        ]
        return response, calls, rows[0], events

    return post


@pytest.mark.parametrize(
    ("command", "docker"),
    [("x" * 16_385, True), ("", True), ("printf '\x00'", True), ("x" * 16_385, False)],
    ids=["too_long", "empty", "nul", "too_long_on_local_executor"],
)
def test_invalid_shell_command_returns_a_completed_tool_error(post_shell_turn, monkeypatch, command, docker):
    def unexpected_docker_call(*args, **kwargs):
        pytest.fail("Invalid commands must be rejected before Docker runs")

    executor = (
        DockerSessionExecutor(run_command=unexpected_docker_call) if docker else LocalSubprocessSessionExecutor()
    )
    monkeypatch.setattr(ai_assistant_tools, "get_session_executor", lambda: executor)

    response, calls, row, events = post_shell_turn(command)

    assert response.status_code == 201
    assert response.json()["kind"] == "assistant_message"
    assert response.json()["message"]["body"] == "OK."
    assert len(calls) == 2
    result = {
        "ok": False,
        "error_code": "shell_command_invalid",
        "message": (
            "Send a shell command of 1 to 16,384 characters with no NUL character. "
            "Put a document into a workspace file with write or edit."
        ),
    }
    tool_message = calls[1]["messages"][-1]
    assert tool_message["role"] == "tool"
    assert tool_message["tool_call_id"] == "call_shell"
    assert json.loads(tool_message["content"]) == result
    assert row["status"] == "completed"
    assert row["result"] == result
    assert row["error_code"] is None
    assert events == ["assistant_workspace_tool_requested", "assistant_workspace_tool_completed"]


def test_shell_docker_required_still_fails_the_turn(post_shell_turn, monkeypatch):
    monkeypatch.setattr(ai_assistant_tools, "get_session_executor", LocalSubprocessSessionExecutor)

    response, calls, row, events = post_shell_turn("printf test")

    assert response.status_code == 409
    assert response.json()["error_code"] == "shell_executor_docker_required"
    assert len(calls) == 1
    assert row["status"] == "failed"
    assert row["error_code"] == "shell_executor_docker_required"
    assert events == ["assistant_workspace_tool_requested", "assistant_workspace_tool_failed"]
