"""Workspace turns apply their timeout to every outbound model attempt."""
import pytest

from app.core.config import get_settings
from test_quick_retry import (
    assistant_retry_turn as assistant_retry_turn,
    fault_completion as fault_completion,
    reply,
    tool_response,
    transient,
)


@pytest.mark.parametrize("timeout", [480.0, 600.0])
def test_workspace_turn_timeout_reaches_steps_continuations_and_retry(
    assistant_retry_turn, monkeypatch, timeout,
):
    if timeout != 480.0:
        monkeypatch.setattr(get_settings(), "assistant_turn_request_timeout_seconds", timeout)
    turn = assistant_retry_turn
    turn["outcomes"].extend([
        (0.25, tool_response("read", {"artifact_id": turn["artifact"]["artifact_id"]})),
        (0.25, {"choices": [{"message": {"content": reply()["answer"]}, "finish_reason": "length"}]}),
        (0.25, transient(503)),
        (0.25, {"content": reply()["answer"]}),
    ])
    response = turn["run"]()
    assert response.status_code == 201, response.text
    assert [call["timeout"] for call in turn["calls"]] == pytest.approx([
        timeout, timeout, timeout, timeout - 0.75 - turn["waits"][0],
    ])
    assert [float(call["headers"]["x-litellm-timeout"]) for call in turn["calls"]] == [
        call["timeout"] for call in turn["calls"]
    ]
