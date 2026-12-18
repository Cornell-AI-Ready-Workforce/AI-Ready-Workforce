"""Replay a refusal and resume from the following step without repeating work."""

from datetime import datetime, timedelta, timezone
import json
from uuid import UUID

import pytest

from app.events.registry import build_stream_events
from app.content.output_html_rules import RULES
from app.repositories.runtime import session_repository
from app.repositories.store import store
from app.services.candidate_workspace_tool_invocations import (
    complete_tool_invocation,
    fail_tool_invocation,
    request_tool_invocation,
)
from app.services.candidate_workspace_turn import resume as turn_resume
from app.services.candidate_workspace_turn.lifecycle import _assistant_tool_invocation_id, _assistant_turn_id
from workspace_turn_helpers import (
    _post_message,
    _record_assistant_turn,
    _session,
)


def _record_pending_change(session_id, message_id, *, tool_name, call_id):
    turn_id = _assistant_turn_id(UUID(session_id), message_id)
    _record_assistant_turn(session_id=session_id, request_message_id=message_id, turn_id=turn_id,
                           terminal_event_type=None)
    return request_tool_invocation(
        invocation_id=_assistant_tool_invocation_id(turn_id, 0), tenant_id="tenant_a", session_id=session_id,
        assistant_turn_id=turn_id, request_message_id=message_id, step_index=0,
        provider_tool_call_id=call_id, tool_name=tool_name, arguments={},
    )


def _failed_prepare_events(row, error_code):
    turn_id = row["assistant_turn_id"]
    step = row["step_index"]
    identity = {
        "actor_type": "assistant", "assistant_turn_id": turn_id, "request_message_id": row["request_message_id"],
        "assistant_tool_invocation_id": row["invocation_id"], "provider_tool_call_id": row["provider_tool_call_id"],
        "step_index": step, "tool_name": row["tool_name"],
    }
    return build_stream_events([
        {"event_type": "assistant_changeset_prepare_requested", "payload": {**identity, "instruction_length": 25},
         "producer_event_id": f"assistant-turn-prepare-requested:{turn_id}:{step}"},
        {"event_type": "assistant_changeset_prepare_failed", "payload": {**identity, "error_code": error_code},
         "producer_event_id": f"assistant-turn-prepare-failed:{turn_id}:{step}"},
    ], producer="assistant_changeset")


@pytest.mark.parametrize("status", ["requested", "completed", "failed"])
@pytest.mark.parametrize("first_error", [
    "output_contract_violation", None,
])
def test_resume_after_change(client, candidate_headers, monkeypatch, status, first_error):
    session_id = _session()
    message_id = _post_message(client, candidate_headers, session_id, "Revise the kickoff email.")
    row = _record_pending_change(session_id, message_id, tool_name="write", call_id="call_0")
    turn_id = row["assistant_turn_id"]
    monkeypatch.setattr("app.services.candidate_workspace_turn.resume._assistant_turn_stale_after", timedelta)
    first = {"ok": False, "error_code": first_error} if first_error else {"status": "applied"}
    if first_error == "output_contract_violation":
        first["refusal_message"] = RULES["refusals"]["generic"]
    preceding = _failed_prepare_events(row, first_error) if first_error else []
    complete_tool_invocation(row["invocation_id"], result=first, preceding_events=preceding)
    second_id = _assistant_tool_invocation_id(turn_id, 1)
    request_tool_invocation(
        invocation_id=second_id, tenant_id="tenant_a", session_id=session_id,
        assistant_turn_id=turn_id, request_message_id=message_id, step_index=1,
        provider_tool_call_id="call_1", tool_name="glob", arguments={"pattern": "**/*"},
    )
    if status == "completed":
        complete_tool_invocation(second_id, result={"matches": []})
    if status == "failed":
        fail_tool_invocation(second_id, error_code="session_not_found")
    calls = []

    def completion(**kwargs):
        calls.append(kwargs)
        return {"choices": [{"message": {"content": "Done."}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)

    def resume():
        return client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
                           json={"request_message_id": message_id})

    response = resume()
    if first_error is None or status == "failed":
        assert response.status_code == 409
        assert response.json()["error_code"] == (
            "assistant_turn_state_malformed" if first_error is None else "session_not_found"
        )
        assert calls == []
        return
    assert response.status_code == 201, response.text
    message = response.json()["message"]
    assert message["body"] == RULES["refusals"]["generic"]
    assert resume().json()["message"] == message
    assert len(calls) == 1
    results = [message for message in calls[0]["messages"] if message["role"] == "tool"]
    assert [message["tool_call_id"] for message in results] == ["call_0", "call_1"]
    assert json.loads(results[0]["content"]) == first
    assert sum(event["event_type"] == "assistant_turn_resume_claimed"
               for event in session_repository.list_events(session_id)) == 1


def _between_event_and_receipt_reads(monkeypatch, action):
    read = turn_resume.list_turn_invocations

    def act_then_read(**kwargs):
        monkeypatch.setattr(turn_resume, "list_turn_invocations", read)
        action()
        return read(**kwargs)

    monkeypatch.setattr(turn_resume, "list_turn_invocations", act_then_read)


def test_duplicate_crosses_both_request_and_completion_commits(client, candidate_headers, monkeypatch):
    session_id = _session()
    message_id = _post_message(client, candidate_headers, session_id, "Revise the kickoff email.")
    turn_id = _assistant_turn_id(UUID(session_id), message_id)
    _record_assistant_turn(session_id=session_id, request_message_id=message_id, turn_id=turn_id,
                           terminal_event_type=None)

    def request():
        row = request_tool_invocation(
            invocation_id=_assistant_tool_invocation_id(turn_id, 0), tenant_id="tenant_a", session_id=session_id,
            assistant_turn_id=turn_id, request_message_id=message_id, step_index=0,
            provider_tool_call_id="call_0", tool_name="write", arguments={},
        )

        def finish():
            result = {"ok": False, "error_code": "stale_base_revision"}
            complete_tool_invocation(row["invocation_id"], result=result,
                                     preceding_events=_failed_prepare_events(row, result["error_code"]))

        _between_event_and_receipt_reads(monkeypatch, finish)

    _between_event_and_receipt_reads(monkeypatch, request)
    response = client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
                           json={"request_message_id": message_id})
    assert response.status_code == 409
    assert response.json()["error_code"] == "assistant_turn_in_progress"
    events = session_repository.list_events(session_id)
    assert [e["event_type"] for e in events][-4:] == [
        "assistant_workspace_tool_requested", "assistant_changeset_prepare_requested",
        "assistant_changeset_prepare_failed", "assistant_workspace_tool_completed",
    ]


@pytest.mark.parametrize("prepared", [False, True])
def test_duplicate_reads_events_before_owner_commits_refusal(client, candidate_headers, monkeypatch, prepared):
    session_id = _session()
    message_id = _post_message(client, candidate_headers, session_id, "Revise the kickoff email.")
    row = _record_pending_change(session_id, message_id, tool_name="write", call_id="call_0")
    result = {"ok": False, "error_code": "stale_base_revision"}
    requested, failed = _failed_prepare_events(row, result["error_code"])
    if prepared:
        store.session_events.append_batch(session_id, [requested])

    def finish():
        complete_tool_invocation(row["invocation_id"], result=result, preceding_events=[requested, failed])

    _between_event_and_receipt_reads(monkeypatch, finish)
    response = client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
                           json={"request_message_id": message_id})
    assert response.status_code == 409
    assert response.json()["error_code"] == "assistant_turn_in_progress"
    events = session_repository.list_events(session_id)
    assert [e["event_type"] for e in events][-3:] == [
        "assistant_changeset_prepare_requested", "assistant_changeset_prepare_failed", "assistant_workspace_tool_completed",
    ]


@pytest.mark.parametrize("case", ["expired", "expires_during_read", "submitted", "wrong_call", "after_expiry", "read"])
def test_orphan_after_interrupted_prepare(client, candidate_headers, monkeypatch, case):
    session_id = _session()
    message_id = _post_message(client, candidate_headers, session_id, "Revise the kickoff email.")
    tool = "read" if case == "read" else "write"
    row = _record_pending_change(session_id, message_id, tool_name=tool, call_id="call_0")
    identity = {**row, "provider_tool_call_id": "other"} if case == "wrong_call" else row
    requested, _ = _failed_prepare_events(identity, "stale_base_revision")
    if case != "after_expiry":
        store.session_events.append_batch(session_id, [requested])

    def expire():
        if case == "submitted":
            session = session_repository.get_session(UUID(session_id))
            session_repository.save_session(session.model_copy(update={"status": "submitted"}))
        with monkeypatch.context() as clock:
            expiry = datetime.now(timezone.utc) + timedelta(minutes=16)
            clock.setattr("app.services.candidate_workspace_turn.lifecycle._now_utc", lambda: expiry)
            poll = client.get(f"/v1/sessions/{session_id}/workspace/conversation", headers=candidate_headers)
            assert poll.status_code == 200

    if case == "expires_during_read":
        _between_event_and_receipt_reads(monkeypatch, expire)
    else:
        expire()
    if case == "after_expiry":
        store.session_events.append_batch(session_id, [requested])

    calls = []

    def completion(**kwargs):
        calls.append(kwargs)
        return {"choices": [{"message": {"content": "Done."}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    url = f"/v1/sessions/{session_id}/workspace/assistant/turn"
    response = client.post(url, headers=candidate_headers, json={"request_message_id": message_id})
    if case not in ("expired", "expires_during_read"):
        assert response.status_code == 409
        assert response.json()["error_code"] == (
            "candidate_workspace_mutation_closed" if case == "submitted" else "assistant_turn_state_malformed"
        )
        assert not calls
        return
    assert response.status_code == 201, response.text
    duplicate = client.post(url, headers=candidate_headers, json={"request_message_id": message_id})
    assert duplicate.json() == response.json()
    assert len(calls) == 1
    assert store.candidate_workspace_tool_invocations[row["invocation_id"]]["error_code"] == "assistant_turn_orphaned"
    events = session_repository.list_events(session_id)
    assert sum(e["event_type"] == "assistant_turn_retry_requested" for e in events) == 1
    assert not any(e["event_type"] == "assistant_changeset_prepare_failed" for e in events)


def test_replay_rejects_recoverable_change_without_prepare_events(client, candidate_headers, monkeypatch):
    session_id = _session()
    message_id = _post_message(client, candidate_headers, session_id, "Revise the kickoff email.")
    row = _record_pending_change(session_id, message_id, tool_name="write", call_id="call_0")
    complete_tool_invocation(row["invocation_id"], result={"ok": False, "error_code": "stale_base_revision"})
    monkeypatch.setattr("app.services.candidate_workspace_turn.resume._assistant_turn_stale_after", timedelta)
    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn",
                        lambda **kwargs: {"choices": [{"message": {"content": "Done."}}]})
    response = client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
                           json={"request_message_id": message_id})
    assert response.status_code == 409
    assert response.json()["error_code"] == "assistant_turn_state_malformed"
