"""API lifespan exit drains an accepted turn before telemetry shutdown."""
import asyncio
from threading import Event

import anyio
import httpx

from app.api import workspace_assistant_turn
from app.api.v1.endpoints import candidate_workspace as endpoint
from app.core import telemetry
from app.main import app
from app.providers.registry import invalidate_tenant_provider_cache
from workspace_turn_helpers import _post_message, _session


def test_lifespan_shutdown_waits_for_an_accepted_turn(client, candidate_headers, monkeypatch, caplog):
    session_id = _session()
    message_id = _post_message(client, candidate_headers, session_id, "Check the sources.")
    entered, release, thread_ended = Event(), Event(), Event()
    monkeypatch.setattr(endpoint, "_TURN_WAIT_SECONDS", 0.01)
    original = endpoint._post_workspace_assistant_turn

    def run(*args):
        try:
            return original(*args)
        finally:
            thread_ended.set()

    def completion(**kwargs):
        entered.set()
        assert release.wait(10)
        return {"choices": [{"message": {"content": "Done."}}]}

    monkeypatch.setattr(endpoint, "_post_workspace_assistant_turn", run)
    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")

    async def exercise():
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        active_runtime = telemetry._runtime
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
            response = await api.post(f"/v1/sessions/{session_id}/workspace/assistant/turn",
                                      headers=candidate_headers, json={"request_message_id": message_id})
            assert response.status_code == 202, response.text
            assert await anyio.to_thread.run_sync(entered.wait, 5)
            shutdown = asyncio.create_task(lifespan.__aexit__(None, None, None))
            try:
                done, _ = await asyncio.wait({shutdown}, timeout=0.05)
                assert not done, "lifespan exited while the accepted turn's thread was still running"
                assert not thread_ended.is_set()
                assert telemetry._runtime is active_runtime
                release.set()
                await shutdown
                assert thread_ended.is_set()
                conversation = await api.get(f"/v1/sessions/{session_id}/workspace/conversation", headers=candidate_headers)
                assert conversation.status_code == 200
                body = conversation.json()
                assert body["active_turn"] is None
                assert any(item["kind"] == "message" and item["message"]["role"] == "assistant"
                           and item["message"]["body"] == "Done." for item in body["items"])
                assert any(item["kind"] == "assistant_turn" and item["outcome"] == "completed" for item in body["items"])
            finally:
                release.set()
                await asyncio.gather(shutdown, *workspace_assistant_turn._BACKGROUND_TURNS, return_exceptions=True)
        return response.json()["turn_id"]

    with caplog.at_level("ERROR", logger="app.api.workspace_assistant_turn"):
        turn_id = anyio.run(exercise)
    assert not any("assistant_turn_background_failed" in record.getMessage() and turn_id in record.getMessage()
                   for record in caplog.records)
