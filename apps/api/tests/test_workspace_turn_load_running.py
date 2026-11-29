"""Load callers settle accepted turns from the conversation."""
import asyncio

import httpx
import pytest

from scripts import scale_workload
from test_workspace_load import workspace_server as workspace_server
from test_workspace_load_outcomes import run_one_batch as run_one_batch


def test_scale_turn_polls_an_accepted_response():
    calls = []

    def respond(request):
        calls.append(request.url.path)
        if request.url.path.endswith("/messages"):
            return httpx.Response(201, json={"message_id": "message"})
        if request.url.path.endswith("/assistant/turn"):
            return httpx.Response(202, json={"kind": "running", "turn_id": "turn"})
        return httpx.Response(200, json={"items": [{"kind": "message", "message": {
            "role": "assistant", "body": "Done.", "metadata": {"request_message_id": "message"},
        }}]})

    with httpx.Client(base_url="http://test", transport=httpx.MockTransport(respond)) as client:
        result = scale_workload.turn(client, {"session_id": "session", "headers": {}})
    assert result["kind"] == "message"
    assert calls == ["/v1/sessions/session/workspace/messages", "/v1/sessions/session/workspace/assistant/turn",
                     "/v1/sessions/session/workspace/conversation"]


@pytest.mark.parametrize("kind", ["assistant_failure", "assistant_turn"])
def test_scale_turn_rejects_a_failed_or_stopped_accepted_turn(kind):
    def respond(request):
        if request.url.path.endswith("/messages"):
            return httpx.Response(201, json={"message_id": "message"})
        if request.url.path.endswith("/assistant/turn"):
            return httpx.Response(202, json={"kind": "running", "turn_id": "turn"})
        item = {"kind": kind, "request_message_id": "message"}
        item.update({"error_code": "assistant_turn_provider_unavailable"} if kind == "assistant_failure"
                    else {"outcome": "stopped"})
        return httpx.Response(200, json={"items": [item]})

    with httpx.Client(base_url="http://test", transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(AssertionError, match="assistant_turn_not_completed"):
            scale_workload.turn(client, {"session_id": "session", "headers": {}})


@pytest.mark.parametrize("failed", [False, True])
def test_batch_load_settles_202_from_conversation(workspace_server, monkeypatch, run_one_batch, failed):
    original = httpx.AsyncClient.request
    message_id = [None]

    async def request(client, method, url, **kwargs):
        if url.endswith("/assistant/turn"):
            return httpx.Response(202, json={"kind": "running", "turn_id": "turn"})
        response = await original(client, method, url, **kwargs)
        if url.endswith("/messages"):
            message_id[0] = response.json()["message_id"]
        if url.endswith("/conversation") and message_id[0]:
            item = ({"kind": "assistant_failure", "request_message_id": message_id[0],
                     "error_code": "assistant_turn_provider_unavailable"} if failed else {
                         "kind": "message", "message": {"role": "assistant", "body": "Done.",
                         "metadata": {"request_message_id": message_id[0]}}})
            return httpx.Response(200, json={"items": [item]})
        return response

    monkeypatch.setattr(httpx.AsyncClient, "request", request)
    base, participants, _, _ = workspace_server
    report = asyncio.run(run_one_batch(base, participants[:1]))
    assert not report["errors_by_route"]
    assert report["turns"][0]["outcome"] == ("assistant_turn_provider_unavailable" if failed else "completed_after_acceptance")
