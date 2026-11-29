"""L530 turn progress in the candidate conversation read, live and finished (synthetic data only)."""

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid4, uuid5

import fakeredis
import pytest
from sqlalchemy import event

from app.db.session import SessionLocal, engine
from app.models.model_calls import LLMCallRecordModel
from app.repositories.runtime import session_repository
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_tool_invocations import (
    complete_tool_invocation,
    fail_tool_invocation,
    request_tool_invocation,
)
from app.services.candidate_workspace_turn import progress_view, turn_progress_store
from helpers import create_frozen_session

MEMO = "outputs/candidate-memo.md"


@pytest.fixture
def live_store(monkeypatch):
    store = turn_progress_store.RedisTurnProgressStore(fakeredis.FakeRedis(decode_responses=True))
    monkeypatch.setattr(turn_progress_store, "get_turn_progress_store", lambda: store)
    return store


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _at(value) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(value)


def _append(session_id: str, event_type: str, turn_id: str, request_message_id: str, **payload) -> dict:
    session_repository.append_events(session_id, [{"event_type": event_type, "payload": {
        "assistant_turn_id": turn_id, "request_message_id": request_message_id, **payload,
    }}], producer="assistant")
    return session_repository.list_events(session_id)[-1]


def _start_turn(client, headers) -> tuple[str, str, str]:
    session_id = str(create_frozen_session(candidate_id="candidate_1", status="active", policy={
        "raw_content_opt_in": True, "assistant_mode": "assessment_ai_assisted", "direct_edit_capability_version": "1.0",
    }).id)
    workspace_service.create_artifact(
        session_id=session_id, artifact_type="report", title="Candidate memo", content="Before",
        created_by_actor="candidate", metadata={"path": MEMO},
    )
    response = client.post(f"/v1/sessions/{session_id}/workspace/messages", headers=headers, json={
        "body": "Revise the memo.", "metadata": {"interaction_type": "ask"},
    })
    assert response.status_code == 201, response.text
    request_message_id = response.json()["message_id"]
    turn_id = str(uuid4())
    _append(session_id, "assistant_turn_started", turn_id, request_message_id, candidate_id="candidate_1")
    return session_id, request_message_id, turn_id


def _record(session_id: str, turn_id: str, step_index: int, *, ended_at: datetime, heading: str | None,
            latency_ms: int = 1500) -> None:
    with SessionLocal.begin() as db:
        db.add(LLMCallRecordModel(
            id=str(uuid4()), tenant_id="tenant_a", agent_type="assistant", provider="litellm",
            model_id_called="assistant-alias", model_id_served="assistant-served",
            purpose="candidate_workspace_assistant_turn", session_id=session_id, assistant_turn_id=turn_id,
            step_index=step_index, request_fingerprint="a" * 64, request_params={}, raw_response_body="{}",
            latency_ms=latency_ms, thought_heading=heading, created_at=ended_at,
        ))


def _tool(session_id: str, request_message_id: str, turn_id: str, step_index: int, finish: str | None = None,
          tool_name: str = "read", arguments: dict | None = None) -> str:
    invocation_id = str(uuid5(NAMESPACE_URL, f"aiw:test-turn-progress:{turn_id}:{step_index}"))
    request_tool_invocation(
        invocation_id=invocation_id, tenant_id="tenant_a", session_id=session_id, assistant_turn_id=turn_id,
        request_message_id=request_message_id, step_index=step_index, provider_tool_call_id=f"call-{step_index}",
        tool_name=tool_name, arguments={"path": MEMO} if arguments is None else arguments,
    )
    if finish == "completed":
        complete_tool_invocation(invocation_id, result={"ok": True})
    elif finish == "failed":
        fail_tool_invocation(invocation_id, error_code="assistant_workspace_tool_result_too_large")
    return invocation_id


def _live(store, session_id: str, turn_id: str, step_index: int, started_at: datetime, heading: str | None) -> None:
    store.set(turn_progress_store.progress_key("tenant_a", session_id, turn_id), json.dumps({
        "step_index": step_index, "started_at": started_at.isoformat(), "heading": heading,
    }), ttl_seconds=600)


def _conversation(client, headers, session_id: str) -> dict:
    response = client.get(f"/v1/sessions/{session_id}/workspace/conversation", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _summary(steps: list[dict]) -> list[tuple]:
    """(kind, heading or label, still open) per step."""
    return [(step["kind"], step["heading"] if step["kind"] == "model" else step["label"], step["ended_at"] is None)
            for step in steps]


def test_live_turn_lists_durable_steps_then_the_call_in_flight(client, candidate_headers, live_store):
    session_id, request_message_id, turn_id = _start_turn(client, candidate_headers)
    record_end = _now() - timedelta(seconds=30)
    _record(session_id, turn_id, 0, ended_at=record_end, heading="Reading the memo draft")
    _tool(session_id, request_message_id, turn_id, 0, "completed")
    live_start = _now()
    _live(live_store, session_id, turn_id, 1, live_start, "Drafting the revised paragraph")

    active_turn = _conversation(client, candidate_headers, session_id)["active_turn"]

    steps = active_turn["progress"]["steps"]
    assert _summary(steps) == [
        ("model", "Reading the memo draft", False),
        ("tool", "Read candidate-memo.md", False),
        ("model", "Drafting the revised paragraph", True),
    ]
    assert (_at(steps[0]["started_at"]), _at(steps[0]["ended_at"])) == (
        record_end - timedelta(milliseconds=1500), record_end,
    )
    assert _at(steps[2]["started_at"]) == live_start
    assert "activity" not in active_turn


def test_live_turn_without_a_live_entry_lists_the_steps_that_exist(client, candidate_headers, live_store):
    session_id, _request_message_id, turn_id = _start_turn(client, candidate_headers)
    assert _conversation(client, candidate_headers, session_id)["active_turn"]["progress"] == {"steps": []}

    _record(session_id, turn_id, 0, ended_at=_now(), heading=None)

    steps = _conversation(client, candidate_headers, session_id)["active_turn"]["progress"]["steps"]
    assert _summary(steps) == [("model", None, False)]


def test_unreachable_live_store_leaves_the_durable_steps(client, candidate_headers, monkeypatch, caplog):
    server = fakeredis.FakeServer()
    server.connected = False
    store = turn_progress_store.RedisTurnProgressStore(fakeredis.FakeRedis(server=server, decode_responses=True))
    monkeypatch.setattr(turn_progress_store, "get_turn_progress_store", lambda: store)
    caplog.set_level(logging.ERROR, logger="aiw.turn_progress")
    session_id, _request_message_id, turn_id = _start_turn(client, candidate_headers)
    _record(session_id, turn_id, 0, ended_at=_now(), heading="Reading the memo draft")

    steps = _conversation(client, candidate_headers, session_id)["active_turn"]["progress"]["steps"]

    assert _summary(steps) == [("model", "Reading the memo draft", False)]
    records = [record for record in caplog.records if record.name == "aiw.turn_progress"]
    assert records and json.loads(records[0].getMessage()) == {
        "event": "turn_progress_read_failed", "tenant_id": "tenant_a", "session_id": session_id,
        "assistant_turn_id": turn_id, "error_type": "ConnectionError",
    }


def test_running_tool_step_uses_the_active_label(client, candidate_headers, live_store):
    session_id, request_message_id, turn_id = _start_turn(client, candidate_headers)
    _record(session_id, turn_id, 0, ended_at=_now() - timedelta(seconds=5), heading="Opening the memo file")
    _tool(session_id, request_message_id, turn_id, 0)

    steps = _conversation(client, candidate_headers, session_id)["active_turn"]["progress"]["steps"]

    assert _summary(steps) == [("model", "Opening the memo file", False), ("tool", "Reading candidate-memo.md", True)]


def test_durable_record_replaces_the_live_entry_of_the_same_call(client, candidate_headers, live_store):
    session_id, _request_message_id, turn_id = _start_turn(client, candidate_headers)
    call_start = _now() - timedelta(seconds=10)
    _live(live_store, session_id, turn_id, 0, call_start, "Live heading for the call")
    _record(session_id, turn_id, 0, ended_at=call_start + timedelta(seconds=4), heading="Durable heading for the call")

    steps = _conversation(client, candidate_headers, session_id)["active_turn"]["progress"]["steps"]
    assert _summary(steps) == [("model", "Durable heading for the call", False)]

    # A continuation call reuses the step index; its live entry starts after the earlier record.
    _live(live_store, session_id, turn_id, 0, call_start + timedelta(seconds=5), "Writing the reply now")
    steps = _conversation(client, candidate_headers, session_id)["active_turn"]["progress"]["steps"]
    assert _summary(steps) == [("model", "Durable heading for the call", False), ("model", "Writing the reply now", True)]


def test_headings_that_fail_the_output_filter_become_null(client, candidate_headers, live_store):
    session_id, _request_message_id, turn_id = _start_turn(client, candidate_headers)
    _record(session_id, turn_id, 0, ended_at=_now() - timedelta(seconds=5), heading="Checking the answer key")
    _live(live_store, session_id, turn_id, 1, _now(), "Reviewing session_submitted timing")

    steps = _conversation(client, candidate_headers, session_id)["active_turn"]["progress"]["steps"]

    assert _summary(steps) == [("model", None, False), ("model", "Reviewing the final submission timing", True)]


def test_generic_v3_headings_pass_the_same_filter():
    label_context = {"artifacts_by_id": {}, "artifact_paths": set(), "assistant_mode": "assessment",
                     "assistant_persona": "generic_v3"}
    records = [{"step_index": 0, "created_at": _now(), "latency_ms": 10, "thought_heading": "Checking the answer key"}]
    live = {"step_index": 1, "started_at": _now().isoformat(), "heading": "Finding the ground truth"}

    steps = progress_view._turn_steps(records, [], label_context, live=live)

    assert [step["heading"] for step in steps] == [None, None]


def test_stopped_turn_keeps_its_interrupted_step_open(client, candidate_headers, live_store):
    session_id, request_message_id, turn_id = _start_turn(client, candidate_headers)
    start = session_repository.list_events(session_id)[-1]
    _record(session_id, turn_id, 0, ended_at=_now() - timedelta(seconds=5), heading="Opening the memo file")
    _tool(session_id, request_message_id, turn_id, 0)
    _live(live_store, session_id, turn_id, 1, _now(), "Never read for an ended turn")
    stop = _append(session_id, "assistant_turn_cancelled", turn_id, request_message_id,
                   cancelled_at=_now().isoformat(), stage="before_tool_step")

    body = _conversation(client, candidate_headers, session_id)

    assert body["active_turn"] is None
    assert [item["kind"] for item in body["items"]] == ["message", "assistant_turn"]
    turn = body["items"][1]
    assert {key: turn[key] for key in ("stream_position", "assistant_turn_id", "request_message_id", "outcome")} == {
        "stream_position": start["stream_position"], "assistant_turn_id": turn_id,
        "request_message_id": request_message_id, "outcome": "stopped",
    }
    assert (_at(turn["started_at"]), _at(turn["ended_at"])) == (_at(start["occurred_at"]), _at(stop["occurred_at"]))
    # The interrupted call keeps its finished label; the read shows it as stopped.
    assert _summary(turn["steps"]) == [("model", "Opening the memo file", False), ("tool", "Read candidate-memo.md", True)]


def test_failed_turn_keeps_the_step_its_failure_closed_open(client, candidate_headers, live_store):
    session_id, request_message_id, turn_id = _start_turn(client, candidate_headers)
    _record(session_id, turn_id, 0, ended_at=_now() - timedelta(seconds=9), heading=None)
    _tool(session_id, request_message_id, turn_id, 0, "failed")
    _record(session_id, turn_id, 1, ended_at=_now() - timedelta(seconds=1), heading=None)
    _tool(session_id, request_message_id, turn_id, 1)
    # The failure append closes the requested call out, after the failure's occurred_at.
    failure = _append(session_id, "assistant_turn_failed", turn_id, request_message_id, error_code="assistant_turn_orphaned")

    turn = next(item for item in _conversation(client, candidate_headers, session_id)["items"]
                if item["kind"] == "assistant_turn")

    assert (turn["outcome"], _at(turn["ended_at"])) == ("failed", _at(failure["occurred_at"]))
    # The close-out closed step 1 after the turn ended; the step keeps no end.
    assert _summary(turn["steps"]) == [
        ("model", None, False), ("tool", "Read candidate-memo.md — failed", False),
        ("model", None, False), ("tool", "Read candidate-memo.md", True),
    ]


def test_turn_from_before_headings_lists_its_calls_without_headings(client, candidate_headers, live_store):
    session_id, request_message_id, turn_id = _start_turn(client, candidate_headers)
    _record(session_id, turn_id, 0, ended_at=_now() - timedelta(seconds=9), heading=None)
    _record(session_id, turn_id, 1, ended_at=_now() - timedelta(seconds=2), heading=None)
    _append(session_id, "assistant_turn_completed", turn_id, request_message_id)

    turn = _conversation(client, candidate_headers, session_id)["items"][1]

    assert (turn["kind"], turn["outcome"]) == ("assistant_turn", "completed")
    assert _summary(turn["steps"]) == [("model", None, False), ("model", None, False)]


def test_turn_validator_follows_the_live_heading(client, candidate_headers, live_store):
    session_id, _request_message_id, turn_id = _start_turn(client, candidate_headers)
    url = f"/v1/sessions/{session_id}/workspace/conversation"
    started = _now()
    _live(live_store, session_id, turn_id, 0, started, "Reading the memo draft")
    etag = client.get(url, headers=candidate_headers).headers["etag"]
    assert ";expires=" in etag
    assert client.get(url, headers={**candidate_headers, "If-None-Match": etag}).status_code == 304

    _live(live_store, session_id, turn_id, 0, started, "Checking the budget totals")
    changed = client.get(url, headers={**candidate_headers, "If-None-Match": etag})

    assert changed.status_code == 200, changed.text
    assert changed.json()["active_turn"]["progress"]["steps"][0]["heading"] == "Checking the budget totals"


def test_turn_progress_reads_stay_narrow(client, candidate_headers, live_store):
    session_id, request_message_id, turn_id = _start_turn(client, candidate_headers)
    _record(session_id, turn_id, 0, ended_at=_now() - timedelta(seconds=5), heading="Opening the memo file")
    _tool(session_id, request_message_id, turn_id, 0, "completed")
    _live(live_store, session_id, turn_id, 1, _now(), "Drafting the revised paragraph")
    url = f"/v1/sessions/{session_id}/workspace/conversation"
    etag = client.get(url, headers=candidate_headers).headers["etag"]
    statements: dict[int, list[str]] = {}
    for status, headers in ((200, candidate_headers), (304, {**candidate_headers, "If-None-Match": etag})):
        seen = statements[status] = []

        def count(conn, cursor, statement, parameters, context, executemany):
            seen.append(statement)

        event.listen(engine, "before_cursor_execute", count)
        try:
            assert client.get(url, headers=headers).status_code == status
        finally:
            event.remove(engine, "before_cursor_execute", count)

    assert sum("llm_call_records.thought_heading" in statement for statement in statements[200]) == 1
    assert not any(f"llm_call_records.{column}" in statement for statement in statements[200]
                   for column in ("raw_response_body", "request_params"))
    assert sum("candidate_workspace_tool_invocations.completed_at" in statement for statement in statements[200]) == 1
    # Results carry whole tool outputs: no statement of the read selects them.
    assert not any(re.search(r"candidate_workspace_tool_invocations\.result\b", statement)
                   for statement in statements[200])
    # The plain validator budget (4, test_workspace_poll_profile) plus the started-turn lookup and its tenant setup.
    assert len(statements[304]) <= 6, statements[304]
    assert sum("event_logs.payload" in statement for statement in statements[304]) == 1
