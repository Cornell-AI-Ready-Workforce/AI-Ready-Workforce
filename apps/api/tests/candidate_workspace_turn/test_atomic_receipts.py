import json
from datetime import datetime, timedelta, timezone

import pytest
from psycopg.errors import QueryCanceled
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError

from app.db.session import engine
from app.services.ai_assistant_tools import AssistantToolError, ai_assistant_host
from app.content.candidate_workspace_identity import canonical_tool_result
from app.repositories.runtime import session_repository
from app.repositories.store import store
from workspace_turn_helpers import (
    _artifact,
    _patch_arguments,
    _post_message,
    _session,
)


@pytest.mark.parametrize(("tool_name", "event_type", "tool_error", "fault"), [
    (*tool, fault)
    for tool in [
        ("read", "assistant_workspace_tool_requested", False),
        ("read", "assistant_workspace_tool_completed", False),
        ("read", "assistant_workspace_tool_failed", True),
        ("patch", "assistant_changeset_prepare_failed", True),
        ("patch", "assistant_workspace_tool_completed", True),
    ]
    for fault in ["poll", "rollback", "mapped_rollback", "terminal_rollback"]
] + [("patch", "assistant_workspace_tool_requested", False, "poll")])
def test_tool_receipt_and_event_are_atomic(
    client, candidate_headers, monkeypatch, tool_name, event_type, tool_error, fault,
):
    from app.services.ai_assistant_tools import AssistantChangesetCompileError

    session_id = _session()
    artifact = _artifact(session_id)
    request_message_id = _post_message(client, candidate_headers, session_id, "Revise the kickoff email.")
    calls = []

    def assistant_completion(**kwargs):
        calls.append(kwargs)
        if len(calls) > 1:
            return {"choices": [{"message": {"content": "Done."}}]}
        arguments = {"artifact_id": artifact["artifact_id"]} if tool_name == "read" else _patch_arguments(
            artifact, "After", summary="Revise kickoff email", rationale="Candidate requested the edit.",
        )
        return {"choices": [{"message": {"content": None, "tool_calls": [{
            "id": "call_atomic", "type": "function",
            "function": {"name": tool_name, "arguments": json.dumps(arguments)},
        }]}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", assistant_completion)
    if tool_error:
        if tool_name == "patch":
            def fail_compile(**_kwargs):
                raise AssistantChangesetCompileError("stale_base_revision")
            monkeypatch.setattr(ai_assistant_host, "compile_changeset_tool_call", fail_compile)
        else:
            original = ai_assistant_host.handle_tool_call

            def fail_read(**kwargs):
                if kwargs["tool_name"] == "read":
                    raise AssistantToolError("assistant_workspace_tool_failed")
                return original(**kwargs)
            monkeypatch.setattr(ai_assistant_host, "handle_tool_call", fail_read)

    observed = []
    before_rows = []
    terminal_faults = []

    def before_event_insert(_connection, _cursor, statement, parameters, context, _executemany):
        if statement.lstrip().startswith((
            "INSERT INTO candidate_workspace_tool_invocations", "UPDATE candidate_workspace_tool_invocations",
        )) and not observed:
            before_rows[:] = store.candidate_workspace_tool_invocations.values_where(session_id=session_id)
        if fault == "terminal_rollback" and statement.lstrip().startswith("INSERT INTO event_logs") and any(
            item.get("event_type") == "assistant_turn_failed" for item in context.compiled_parameters
        ):
            terminal_faults.append(True)
            raise OperationalError(statement, parameters, QueryCanceled("injected_terminal_write_failure"))
        if observed:
            return
        if not statement.lstrip().startswith("INSERT INTO event_logs") or not any(
            item.get("event_type") == event_type for item in context.compiled_parameters
        ):
            return
        poll = client.get(f"/v1/sessions/{session_id}/workspace/conversation", headers=candidate_headers)
        rows = store.candidate_workspace_tool_invocations.values_where(session_id=session_id)
        observed.append((poll.status_code, [row["status"] for row in rows]))
        if fault != "poll":
            cause = QueryCanceled if fault == "mapped_rollback" else RuntimeError
            raise OperationalError(statement, parameters, cause("injected_event_write_failure"))

    event.listen(engine, "before_cursor_execute", before_event_insert)
    try:
        response = client.post(
            f"/v1/sessions/{session_id}/workspace/assistant/turn",
            headers=candidate_headers, json={"request_message_id": request_message_id},
        )
    finally:
        event.remove(engine, "before_cursor_execute", before_event_insert)

    prior_statuses = [] if event_type == "assistant_workspace_tool_requested" else ["requested"]
    assert observed == [(200, prior_statuses)]
    rows = store.candidate_workspace_tool_invocations.values_where(session_id=session_id)
    events = session_repository.list_events(session_id)
    if fault != "poll":
        assert response.status_code == 503, response.text
        assert response.json()["error_code"] == (
            "database_statement_timeout" if fault == "mapped_rollback" else "assistant_turn_provider_unavailable"
        )
        absent = {event_type} - {"assistant_workspace_tool_failed"}
        if tool_name == "patch" and tool_error:
            absent.update({
                "assistant_changeset_prepare_requested", "assistant_changeset_prepare_failed",
                "assistant_workspace_tool_completed",
            })
        assert not any(item["event_type"] in absent for item in events)
        if fault == "terminal_rollback":
            assert terminal_faults == [True]
            assert rows == before_rows
            assert not any(item["event_type"] in {"assistant_workspace_tool_failed", "assistant_turn_failed"}
                           for item in events)
            poll = client.get(f"/v1/sessions/{session_id}/workspace/conversation", headers=candidate_headers)
            assert poll.status_code == 200, poll.text
            assert poll.json()["active_turn"]["request_message_id"] == request_message_id
            # A later request repairs a crashed synchronous turn after its orphan TTL.
            recovery_now = datetime.now(timezone.utc) + timedelta(minutes=16)
            monkeypatch.setattr("app.services.candidate_workspace_turn.lifecycle._now_utc", lambda: recovery_now)
            next_message_id = _post_message(client, candidate_headers, session_id, "Revise the kickoff email.")
            recovered = client.post(
                f"/v1/sessions/{session_id}/workspace/assistant/turn",
                headers=candidate_headers, json={"request_message_id": next_message_id},
            )
            assert recovered.status_code == 201, recovered.text
            rows = store.candidate_workspace_tool_invocations.values_where(session_id=session_id)
            events = session_repository.list_events(session_id)
        error_code = "assistant_turn_orphaned" if fault == "terminal_rollback" else "assistant_turn_provider_unavailable"
        assert [row["status"] for row in rows] == ["failed"] * len(before_rows)
        assert all(row["error_code"] == error_code and row["completed_at"] is not None for row in rows)
        poll = client.get(f"/v1/sessions/{session_id}/workspace/conversation", headers=candidate_headers)
        assert poll.status_code == 200, poll.text
        failure = next(item for item in poll.json()["items"] if item["kind"] == "assistant_failure")
        assert failure["request_message_id"] == request_message_id
        assert failure["error_code"] == error_code
        turn_events = [item for item in events if item["payload"].get("request_message_id") == request_message_id]
        assert turn_events[-1]["event_type"] == "assistant_turn_failed"
        if rows:
            assert turn_events[-2]["event_type"] == "assistant_workspace_tool_failed"
            with engine.connect() as connection:
                stored = connection.execute(text(
                    "SELECT payload::text FROM event_logs WHERE session_id = :session_id "
                    "AND event_type = 'assistant_workspace_tool_failed'"
                ), {"session_id": session_id}).scalar_one()
            assert stored == json.dumps({
                "actor_type": "assistant", "assistant_turn_id": rows[0]["assistant_turn_id"],
                "request_message_id": request_message_id, "assistant_tool_invocation_id": rows[0]["invocation_id"],
                "provider_tool_call_id": "call_atomic", "step_index": 0, "tool_name": tool_name,
                "error_code": error_code,
            })
    else:
        assert response.status_code == (409 if tool_name == "read" and tool_error else 201), response.text
        poll = client.get(f"/v1/sessions/{session_id}/workspace/conversation", headers=candidate_headers)
        assert poll.status_code == 200, poll.text
        # PostgreSQL json preserves these bytes for the research export (L288).
        common = {
            "actor_type": "assistant", "assistant_turn_id": rows[0]["assistant_turn_id"],
            "request_message_id": request_message_id, "assistant_tool_invocation_id": rows[0]["invocation_id"],
            "provider_tool_call_id": "call_atomic", "step_index": 0, "tool_name": tool_name,
        }
        with engine.connect() as connection:
            stored = connection.execute(text(
                "SELECT event_type, payload::text FROM event_logs WHERE session_id = :session_id "
                "AND event_type IN ('assistant_workspace_tool_requested', 'assistant_workspace_tool_completed', "
                "'assistant_workspace_tool_failed', 'assistant_changeset_prepare_failed') ORDER BY stream_position"
            ), {"session_id": session_id}).all()
        for kind, payload in stored:
            expected = dict(common)
            if kind == "assistant_workspace_tool_completed":
                expected.update(result_bytes=len(canonical_tool_result(rows[0]["result"]).encode("utf-8")),
                                result_sha256=rows[0]["result_sha256"])
            elif kind.endswith("failed"):
                expected["error_code"] = "stale_base_revision" if tool_name == "patch" else "assistant_workspace_tool_failed"
            assert payload == json.dumps(expected)
