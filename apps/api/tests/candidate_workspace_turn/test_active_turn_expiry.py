"""A long-running turn stays active only while its own work advances."""

from datetime import datetime, timedelta, timezone

import pytest
from workspace_turn_helpers import _post_message, _record_assistant_turn, _session

from app.api import workspace_conversation_poll
from app.providers.registry import invalidate_tenant_provider_cache
from app.repositories.runtime import session_repository
from app.services.candidate_workspace_tool_invocations import (
    fail_tool_invocation,
    request_tool_invocation,
)
from app.services.candidate_workspace_turn import lifecycle


def start(client, headers):
    session = _session()
    message = _post_message(client, headers, session, "Read the brief.")
    turn = lifecycle._assistant_turn_id(session, message)
    _record_assistant_turn(
        session_id=session, request_message_id=message, turn_id=turn,
        terminal_event_type=None, occurred_at=datetime.now(timezone.utc) - timedelta(minutes=16),
    )
    return session, message, turn


def read(session, message, turn):
    return request_tool_invocation(
        invocation_id=lifecycle._assistant_tool_invocation_id(turn, 0),
        tenant_id="tenant_a", session_id=session, assistant_turn_id=turn,
        request_message_id=message, step_index=0, provider_tool_call_id="active-read",
        tool_name="read", arguments={"path": "sources/brief.md"},
    )


def activity(session, turn):
    return max(datetime.fromisoformat(event["occurred_at"]) for event in session_repository.list_events(session)
               if event["payload"].get("assistant_turn_id") == turn)


@pytest.mark.parametrize("step", ["requested", "failed", "resume"])
def test_poll_and_retry_hold_a_recent_step_until_inactive(client, candidate_headers, monkeypatch, step):
    session, message, turn = start(client, candidate_headers)
    if step == "resume":
        session_repository.append_events(session, [{
            "event_type": "assistant_turn_resume_claimed",
            "payload": {"assistant_turn_id": turn, "request_message_id": message, "resume_generation": 1},
        }], producer="assistant")
    else:
        row = read(session, message, turn)
        if step == "failed":
            fail_tool_invocation(row["invocation_id"], error_code="artifact_not_found")
    base = f"/v1/sessions/{session}/workspace"
    probe = base + "/conversation"
    expires = activity(session, turn) + lifecycle._assistant_turn_stale_after()
    now = expires - timedelta(seconds=1)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)

    monkeypatch.setattr(lifecycle, "_now_utc", lambda: now)
    monkeypatch.setattr(workspace_conversation_poll, "datetime", Clock)
    response = client.get(probe, headers=candidate_headers)
    assert response.status_code == 200
    assert response.json()["active_turn"]["assistant_turn_id"] == turn
    assert response.headers["etag"].endswith(f';expires={expires.isoformat()}"')
    cached = {**candidate_headers, "If-None-Match": response.headers["etag"]}
    assert client.get(probe, headers=cached).status_code == 304

    # No duplicate provider call while a recent step is still valid.
    def unexpected(**kwargs):
        pytest.fail("launched a second model call")

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", unexpected)
    invalidate_tenant_provider_cache("tenant_a")
    retry = client.post(base + "/assistant/turn", headers=candidate_headers, json={"request_message_id": message})
    assert retry.status_code == 409 and retry.json()["error_code"] == "assistant_turn_in_progress"

    now = expires
    after = client.get(probe, headers=cached)
    assert after.status_code == 200
    assert after.json()["active_turn"] is None
    assert after.json()["items"][-1]["error_code"] == "assistant_turn_orphaned"


def test_new_work_before_the_expiry_lock_prevents_a_false_failure(client, candidate_headers, monkeypatch):
    session, message, turn = start(client, candidate_headers)
    append = lifecycle._append_event
    completed = []

    def raced(*args, **kwargs):
        completed.append(read(session, message, turn))
        return append(*args, **kwargs)

    monkeypatch.setattr(lifecycle, "_append_event", raced)
    response = client.get(f"/v1/sessions/{session}/workspace/conversation", headers=candidate_headers)
    assert response.status_code == 200 and len(completed) == 1
    assert response.json()["active_turn"]["assistant_turn_id"] == turn
    assert not any(event["event_type"] == "assistant_turn_failed" for event in session_repository.list_events(session))


@pytest.mark.parametrize("concurrent", ["tool", "stop"])
def test_resume_claim_rechecks_the_turn_under_lock(client, candidate_headers, monkeypatch, concurrent):
    from app.services.candidate_workspace_turn import resume

    session = _session()
    message = _post_message(client, candidate_headers, session, "Read the brief.")
    turn = lifecycle._assistant_turn_id(session, message)
    _record_assistant_turn(
        session_id=session, request_message_id=message, turn_id=turn, terminal_event_type=None,
        occurred_at=datetime.now(timezone.utc) - lifecycle._assistant_turn_stale_after() - timedelta(seconds=1),
    )
    url = f"/v1/sessions/{session}/workspace/assistant/turn"
    claim = resume._append_event
    progress = []
    calls = []

    def raced(*args, **kwargs):
        if concurrent == "tool":
            progress.append(read(session, message, turn))
        else:
            stop = client.post(url + "/cancel", headers=candidate_headers, json={"request_message_id": message})
            assert stop.status_code == 200
            progress.append(stop.json())
        return claim(*args, **kwargs)

    def completion(**kwargs):
        calls.append(True)
        return {"choices": [{"message": {"content": "Done."}}]}

    monkeypatch.setattr(resume, "_append_event", raced)
    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")
    response = client.post(url, headers=candidate_headers, json={"request_message_id": message})
    assert len(progress) == 1
    events = [event["event_type"] for event in session_repository.list_events(session)]
    assert "assistant_turn_resume_claimed" not in events
    assert not calls
    if concurrent == "tool":
        assert response.status_code == 409 and response.json()["error_code"] == "assistant_turn_in_progress"
    else:
        assert response.status_code == 201 and response.json()["kind"] == "cancelled"
        assert "assistant_turn_cancelled" in events
