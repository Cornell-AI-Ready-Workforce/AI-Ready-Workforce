"""L530 turn progress: one step per tool call, the cut at a stop or failure, and the finished-turn validator."""

from datetime import timedelta
from uuid import UUID

import fakeredis
import pytest
from sqlalchemy import func, select

from app.db.session import SessionLocal
from app.models.model_calls import LLMCallRecordModel
from app.repositories.runtime import session_repository
from app.services import assistant_interaction
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_tool_invocations import complete_tool_invocation
from app.services.candidate_workspace_turn import turn_progress_store
from test_turn_progress_view import (
    MEMO, _append, _at, _conversation, _live, _now, _record, _start_turn, _summary, _tool,
)

HIDDEN = "outputs/hidden rubric.md"


@pytest.fixture
def live_store(monkeypatch):
    # The same fixture as test_turn_progress_view: an imported fixture trips ruff F811 at each use.
    store = turn_progress_store.RedisTurnProgressStore(fakeredis.FakeRedis(decode_responses=True))
    monkeypatch.setattr(turn_progress_store, "get_turn_progress_store", lambda: store)
    return store


def _turn_item(client, headers, session_id: str) -> dict:
    return next(item for item in _conversation(client, headers, session_id)["items"] if item["kind"] == "assistant_turn")


@pytest.mark.parametrize(("tool_name", "arguments", "running", "finished"), [
    ("todo", {"items": [{"content": "Outline the memo", "status": "pending"}]}, "Working", "Planned work"),
    ("question", {"question": "Which quarter?"}, "Preparing a question", "Asked a question"),
    ("read", {"path": "outputs/missing.md"}, "Reading a file", "Read a file"),
    ("read", {"paths": [MEMO, "outputs/missing.md", "outputs/plan.md"]},
     "Reading candidate-memo.md, plan.md", "Read request for candidate-memo.md, plan.md"),
    ("read", {"paths": [MEMO, HIDDEN]}, "Reading a file", "Read a file"),
    ("read", {"path": HIDDEN}, "Reading a file", "Read a file"),
    ("patch", {"files": [{"path": MEMO, "content": "After"}, {"path": "outputs/plan.md", "content": "Plan"}]},
     "Drafting changes", "Proposed changes to candidate-memo.md, plan.md"),
], ids=["todo", "question", "read-outside-paths", "group", "group-policy-dropped", "read-policy-dropped", "multi-file-patch"])
def test_each_tool_call_is_one_step(client, candidate_headers, live_store, tool_name, arguments, running, finished):
    session_id, request_message_id, turn_id = _start_turn(client, candidate_headers)
    workspace_service.create_artifact(
        session_id=session_id, artifact_type="report", title="Notes", content="Notes",
        created_by_actor="candidate", metadata={"path": HIDDEN},
    )
    workspace_service.create_artifact(
        session_id=session_id, artifact_type="report", title="Plan", content="Plan",
        created_by_actor="candidate", metadata={"path": "outputs/plan.md"},
    )
    invocation_id = _tool(session_id, request_message_id, turn_id, 0, tool_name=tool_name, arguments=arguments)

    live = _conversation(client, candidate_headers, session_id)["active_turn"]["progress"]["steps"]
    assert _summary(live) == [("tool", running, True)]

    complete_tool_invocation(invocation_id, result={"ok": True})
    live = _conversation(client, candidate_headers, session_id)["active_turn"]["progress"]["steps"]
    assert _summary(live) == [("tool", finished, False)]

    _append(session_id, "assistant_turn_completed", turn_id, request_message_id)
    assert _summary(_turn_item(client, candidate_headers, session_id)["steps"]) == [("tool", finished, False)]


def test_historical_todo_does_not_enter_chat_history_or_reviewer_messages(
    client, candidate_headers, reviewer_headers, live_store,
):
    session_id, request_id, turn_id = _start_turn(client, candidate_headers)
    url = f"/v1/sessions/{session_id}/workspace/messages"
    before = client.get(url, headers=reviewer_headers)
    assert before.status_code == 200, before.text
    plan = {"items": [{"id": "one", "label": "Inspect", "status": "pending"}]}
    invocation_id = _tool(session_id, request_id, turn_id, 0, tool_name="todo", arguments=plan)
    complete_tool_invocation(invocation_id, result=plan)
    _append(session_id, "assistant_turn_completed", turn_id, request_id)

    assert assistant_interaction.workspace_conversation(UUID(session_id), tenant_id="tenant_a") == ("User: Revise the memo.", False)
    after = client.get(url, headers=reviewer_headers)
    assert after.status_code == 200, after.text
    assert after.json() == before.json()


def test_nul_escape_in_tool_arguments_keeps_the_reads_working(client, candidate_headers, live_store):
    session_id, request_message_id, turn_id = _start_turn(client, candidate_headers)
    # A jsonb cast of the column fails on the \u0000 escape (22P05, #420).
    _tool(session_id, request_message_id, turn_id, 0, "failed", tool_name="shell", arguments={"command": "cat a\x00b"})
    _append(session_id, "assistant_turn_failed", turn_id, request_message_id,
            error_code="assistant_workspace_tool_failed")

    assert _summary(_turn_item(client, candidate_headers, session_id)["steps"]) == [
        ("tool", "Ran a read-only command — failed", False),
    ]
    # The next turn's history build reads the same conversation.
    history, _truncated = assistant_interaction.workspace_conversation(UUID(session_id), tenant_id="tenant_a")
    assert history == "User: Revise the memo."


def test_stop_during_a_model_call_keeps_one_step_that_its_late_record_fills(client, candidate_headers, live_store):
    session_id, request_message_id, turn_id = _start_turn(client, candidate_headers)
    start = session_repository.list_events(session_id)[-1]
    _live(live_store, session_id, turn_id, 0, _now(), "Reading the memo draft")
    _append(session_id, "assistant_turn_cancelled", turn_id, request_message_id,
            cancelled_at=_now().isoformat(), stage="endpoint")

    steps = _turn_item(client, candidate_headers, session_id)["steps"]
    assert _summary(steps) == [("model", None, True)]
    assert _at(steps[0]["started_at"]) == _at(start["occurred_at"])

    # Stop does not abort the call: its record lands after the stop and takes the step's place.
    _record(session_id, turn_id, 0, ended_at=_now() + timedelta(seconds=1), heading="Returned after the stop")

    turn = _turn_item(client, candidate_headers, session_id)
    assert (turn["outcome"], _summary(turn["steps"])) == ("stopped", [("model", "Returned after the stop", True)])
    with SessionLocal() as db:  # the record stays for accounting
        assert db.scalar(select(func.count()).where(LLMCallRecordModel.assistant_turn_id == turn_id)) == 1


def test_provider_failure_on_the_first_call_leaves_one_thinking_step(client, candidate_headers, live_store):
    session_id, request_message_id, turn_id = _start_turn(client, candidate_headers)
    start = session_repository.list_events(session_id)[-1]
    # A provider failure writes no record.
    _append(session_id, "assistant_turn_failed", turn_id, request_message_id,
            error_code="assistant_turn_provider_unavailable")

    turn = _turn_item(client, candidate_headers, session_id)

    assert (turn["outcome"], _summary(turn["steps"])) == ("failed", [("model", None, True)])
    assert _at(turn["steps"][0]["started_at"]) == _at(start["occurred_at"])


def test_failure_after_a_call_returned_adds_no_thinking_step(client, candidate_headers, live_store):
    session_id, request_message_id, turn_id = _start_turn(client, candidate_headers)
    _record(session_id, turn_id, 0, ended_at=_now() - timedelta(seconds=5), heading="Opening the memo file")
    # The call returned a tool the turn may not use. The turn fails without another call, so no record follows.
    _append(session_id, "assistant_turn_failed", turn_id, request_message_id,
            error_code="assistant_turn_tool_not_allowed")

    turn = _turn_item(client, candidate_headers, session_id)

    assert (turn["outcome"], _summary(turn["steps"])) == ("failed", [("model", "Opening the memo file", False)])


def test_step_limit_after_a_finished_tool_call_adds_no_thinking_step(client, candidate_headers, live_store):
    session_id, request_message_id, turn_id = _start_turn(client, candidate_headers)
    _record(session_id, turn_id, 0, ended_at=_now() - timedelta(seconds=5), heading="Opening the memo file")
    _tool(session_id, request_message_id, turn_id, 0, "completed")
    # The loop fails the turn after its last tool call, without another call.
    _append(session_id, "assistant_turn_failed", turn_id, request_message_id,
            error_code="assistant_turn_tool_step_limit_exceeded")

    assert _summary(_turn_item(client, candidate_headers, session_id)["steps"]) == [
        ("model", "Opening the memo file", False), ("tool", "Read candidate-memo.md", False),
    ]


def test_call_that_returns_after_the_stop_instant_ends_before_its_tool_step(client, candidate_headers, live_store):
    session_id, request_message_id, turn_id = _start_turn(client, candidate_headers)
    # Stop takes its time before the session lock. The call returns after that time, and its tool row commits
    # under the lock before the stop event.
    stop_clock = _now()
    _record(session_id, turn_id, 0, ended_at=stop_clock + timedelta(milliseconds=5), heading="Opening the memo file")
    _tool(session_id, request_message_id, turn_id, 0)
    session_repository.append_events(session_id, [{
        "event_type": "assistant_turn_cancelled", "occurred_at": stop_clock, "payload": {
            "assistant_turn_id": turn_id, "request_message_id": request_message_id,
            "cancelled_at": stop_clock.isoformat(), "stage": "endpoint",
        },
    }], producer="assistant")

    steps = _turn_item(client, candidate_headers, session_id)["steps"]

    # Only the step that sorts last stays open.
    assert _summary(steps) == [("model", "Opening the memo file", False), ("tool", "Read candidate-memo.md", True)]
    assert _at(steps[0]["ended_at"]) > stop_clock


def test_stop_during_a_tool_call_keeps_its_finished_label_open(client, candidate_headers, live_store):
    session_id, request_message_id, turn_id = _start_turn(client, candidate_headers)
    _record(session_id, turn_id, 0, ended_at=_now() - timedelta(seconds=5), heading="Opening the memo file")
    invocation_id = _tool(session_id, request_message_id, turn_id, 0)
    _append(session_id, "assistant_turn_cancelled", turn_id, request_message_id,
            cancelled_at=_now().isoformat(), stage="endpoint")
    expected = [("model", "Opening the memo file", False), ("tool", "Read candidate-memo.md", True)]
    assert _summary(_turn_item(client, candidate_headers, session_id)["steps"]) == expected

    # Stop does not abort the call: it completes after the stop event and stays interrupted.
    complete_tool_invocation(invocation_id, result={"ok": True})

    assert _summary(_turn_item(client, candidate_headers, session_id)["steps"]) == expected


def test_tool_call_that_completes_before_the_stop_event_is_finished(client, candidate_headers, live_store):
    session_id, request_message_id, turn_id = _start_turn(client, candidate_headers)
    _record(session_id, turn_id, 0, ended_at=_now() - timedelta(seconds=5), heading="Opening the memo file")
    invocation_id = _tool(session_id, request_message_id, turn_id, 0)
    # The cancel takes its time before the session lock; the tool completes inside the lock first.
    stop_clock = _now()
    complete_tool_invocation(invocation_id, result={"ok": True})
    session_repository.append_events(session_id, [{
        "event_type": "assistant_turn_cancelled", "occurred_at": stop_clock, "payload": {
            "assistant_turn_id": turn_id, "request_message_id": request_message_id,
            "cancelled_at": stop_clock.isoformat(), "stage": "endpoint",
        },
    }], producer="assistant")

    steps = _turn_item(client, candidate_headers, session_id)["steps"]

    # The next model call was running at the stop.
    assert _summary(steps) == [
        ("model", "Opening the memo file", False), ("tool", "Read candidate-memo.md", False), ("model", None, True),
    ]
    assert _at(steps[1]["ended_at"]) > stop_clock
    assert _at(steps[2]["started_at"]) == _at(steps[1]["ended_at"])


def test_finished_turn_validator_reads_no_live_entry(client, candidate_headers, live_store, monkeypatch):
    session_id, request_message_id, turn_id = _start_turn(client, candidate_headers)
    _live(live_store, session_id, turn_id, 0, _now(), "Reading the memo draft")
    url = f"/v1/sessions/{session_id}/workspace/conversation"
    etag = client.get(url, headers=candidate_headers).headers["etag"]
    _append(session_id, "assistant_turn_completed", turn_id, request_message_id)
    reads: list[str] = []
    real_get = live_store.get
    monkeypatch.setattr(live_store, "get", lambda key: reads.append(key) or real_get(key))

    response = client.get(url, headers={**candidate_headers, "If-None-Match": etag})

    assert response.status_code == 200, response.text
    assert response.json()["active_turn"] is None
    assert reads == []
