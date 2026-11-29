"""Bounded turn responses preserve claims, outcomes, and thread capacity."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import gc
from threading import Event, Lock
import time

from anyio import CapacityLimiter
import pytest

from app.api.v1.endpoints import candidate_workspace as endpoint
from app.providers.registry import invalidate_tenant_provider_cache
from app.services import candidate_workspace_assistant_turn as turns
from app.services.candidate_workspace_turn.errors import CandidateWorkspaceAssistantTurnError
from workspace_turn_helpers import _post_message, _session


@pytest.fixture
def slow_turn(client, candidate_headers, monkeypatch):
    monkeypatch.setattr(endpoint, "_TURN_WAIT_SECONDS", 0.01, raising=False)
    session_id = _session()
    message_id = _post_message(client, candidate_headers, session_id, "Check the sources.")
    entered, release = Event(), Event()
    state = dict(session_id=session_id, message_id=message_id, entered=entered, release=release, fail=False)

    def completion(**kwargs):
        entered.set()
        assert release.wait(15)
        if state["fail"]:
            raise ValueError("PRIVATE_PROVIDER_DETAIL")
        return {"choices": [{"message": {"content": "Done."}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")
    with client, ThreadPoolExecutor(max_workers=1) as pool:
        futures = []

        def start():
            future = pool.submit(client.post, f"/v1/sessions/{session_id}/workspace/assistant/turn",
                                 headers=candidate_headers, json={"request_message_id": message_id})
            futures.append(future)
            return future

        state["start"] = start
        yield state
        release.set()
        for future in futures:
            future.result(timeout=5)
        client.portal.call(asyncio.sleep, 0.02)


def conversation(client, headers, state, *, settled=False):
    deadline = time.monotonic() + 5
    while True:
        response = client.get(f"/v1/sessions/{state['session_id']}/workspace/conversation", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        if not settled or body["active_turn"] is None:
            return body
        assert time.monotonic() < deadline
        time.sleep(0.01)


@pytest.mark.parametrize("outcome", ["success", "failure", "cancel"])
def test_running_turn_finishes_through_conversation(slow_turn, client, candidate_headers, caplog, outcome):
    state = slow_turn
    state["fail"] = outcome == "failure"
    with caplog.at_level("ERROR"):
        future = state["start"]()
        assert state["entered"].wait(5)
        response = future.result(timeout=0.5)
        assert response.status_code == 202, response.text
        active = conversation(client, candidate_headers, state)["active_turn"]
        assert response.json() == {"kind": "running", "turn_id": active["assistant_turn_id"]}
        gc.collect()
        duplicate = client.post(f"/v1/sessions/{state['session_id']}/workspace/assistant/turn",
                                headers=candidate_headers, json={"request_message_id": state["message_id"]})
        assert duplicate.status_code == 409
        assert duplicate.json()["error_code"] == "assistant_turn_in_progress"
        if outcome == "cancel":
            cancelled = client.post(f"/v1/sessions/{state['session_id']}/workspace/assistant/turn/cancel",
                                    headers=candidate_headers, json={"request_message_id": state["message_id"]})
            assert cancelled.status_code == 200
            assert cancelled.json()["status"] == "cancelled"
        state["release"].set()
        body = conversation(client, candidate_headers, state, settled=True)
        client.portal.call(asyncio.sleep, 0.02)
    terminal = [item for item in body["items"] if item["kind"] == "assistant_turn"]
    assert [item["outcome"] for item in terminal] == [{"success": "completed", "failure": "failed", "cancel": "stopped"}[outcome]]
    replies = [item for item in body["items"] if item["kind"] == "message" and item["message"]["role"] == "assistant"]
    failures = [item for item in body["items"] if item["kind"] == "assistant_failure"]
    assert len(replies) == int(outcome == "success")
    assert len(failures) == int(outcome == "failure")
    if outcome == "failure":
        assert failures[0]["error_code"] == "assistant_turn_provider_unavailable"
        logs = [record.getMessage() for record in caplog.records if "background_failed" in record.getMessage()]
        assert len(logs) == 1
        assert active["assistant_turn_id"] in logs[0] and "exception_class=HTTPException" in logs[0]
        assert "PRIVATE_PROVIDER_DETAIL" not in logs[0]


def test_no_running_response_before_start_claim(slow_turn, client, candidate_headers, monkeypatch):
    state = slow_turn
    preparing, ready = Event(), Event()
    prepare = turns.prepare_assistant_interaction

    def delayed_prepare(**kwargs):
        preparing.set()
        assert ready.wait(5)
        return prepare(**kwargs)

    monkeypatch.setattr(turns, "prepare_assistant_interaction", delayed_prepare)
    future = state["start"]()
    try:
        assert preparing.wait(5)
        with pytest.raises(TimeoutError):
            future.result(timeout=0.05)
        assert conversation(client, candidate_headers, state)["active_turn"] is None
        ready.set()
        response = future.result(timeout=0.5)
        assert response.status_code == 202
        assert response.json()["turn_id"] == conversation(client, candidate_headers, state)["active_turn"]["assistant_turn_id"]
    finally:
        ready.set()


@pytest.mark.parametrize("code,status", [("request_message_not_found", 404), ("assistant_turn_in_progress", 409)])
def test_preclaim_errors_stay_synchronous(slow_turn, monkeypatch, code, status):
    entered, release = Event(), Event()

    def reject(**kwargs):
        entered.set()
        assert release.wait(5)
        raise CandidateWorkspaceAssistantTurnError(code)

    monkeypatch.setattr(turns, "_require_request_message", reject)
    future = slow_turn["start"]()
    try:
        assert entered.wait(5)
        with pytest.raises(TimeoutError):
            future.result(timeout=0.05)
        release.set()
        response = future.result(timeout=0.5)
        assert response.status_code == status
        assert response.json()["error_code"] == code
    finally:
        release.set()


def test_next_turn_waits_for_threads_at_configured_limit(client, candidate_headers, monkeypatch):
    limit = 2
    limiter = CapacityLimiter(limit)
    monkeypatch.setattr(endpoint, "_ASSISTANT_TURN_LIMITER", limiter)
    monkeypatch.setattr(endpoint, "_TURN_WAIT_SECONDS", 0.01, raising=False)
    requests = []
    for _ in range(limit + 1):
        session_id = _session()
        message_id = _post_message(client, candidate_headers, session_id, "Check the sources.")
        requests.append((session_id, message_id))
    entered, release, lock = Event(), Event(), Lock()
    count = [0]

    def completion(**kwargs):
        with lock:
            count[0] += 1
            if count[0] == limit:
                entered.set()
        assert release.wait(20)
        return {"choices": [{"message": {"content": "Done."}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")

    def post(row):
        session_id, message_id = row
        return client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
                           json={"request_message_id": message_id})

    with client, ThreadPoolExecutor(max_workers=limit + 1) as pool:
        running = [pool.submit(post, row) for row in requests[:limit]]
        try:
            assert entered.wait(10)
            assert [future.result(timeout=0.5).status_code for future in running] == [202] * limit
            assert client.portal.call(lambda: limiter.borrowed_tokens) == limit
            queued = pool.submit(post, requests[limit])
            with pytest.raises(TimeoutError):
                queued.result(timeout=0.1)
            assert count[0] == limit
            release.set()
            assert queued.result(timeout=5).status_code in {201, 202}
            for session_id, _ in requests:
                conversation(client, candidate_headers, {"session_id": session_id}, settled=True)
            client.portal.call(asyncio.sleep, 0.02)
            assert count[0] == limit + 1
            assert client.portal.call(lambda: limiter.borrowed_tokens) == 0
        finally:
            release.set()
