"""Atomic tool receipt writes must keep invocation and session reads tenant scoped."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Event
from uuid import uuid4

import pytest
from sqlalchemy import event
from sqlalchemy.exc import DBAPIError

from app.core.principal_context import PrincipalContext, with_principal
from app.events.registry import build_stream_events
from app.repositories.sql_store_domains.workspace_errors import CandidateWorkspaceToolEffectError
from app.repositories.sql_store import SQLStore
from tests_tenancy_postgres.test_event_stream_append_only import _factory, _seed_session


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


@pytest.mark.parametrize("status", ["requested", "completed", "failed"])
def test_tool_receipt_reads_and_replays_are_tenant_scoped(owner_engine, runtime_engine, status):
    tenant_id = f"tenant_tools_{uuid4().hex[:8]}"
    other_tenant_id = f"tenant_tools_{uuid4().hex[:8]}"
    session_id = _seed_session(owner_engine, tenant_id)
    other_session_id = _seed_session(owner_engine, other_tenant_id)
    factory = _factory(runtime_engine)
    store = SQLStore(session_factory=factory, tenant_session_factory=factory)
    now = datetime.now(timezone.utc)
    request = {
        "invocation_id": str(uuid4()), "tenant_id": tenant_id, "session_id": session_id,
        "assistant_turn_id": str(uuid4()), "request_message_id": str(uuid4()), "step_index": 0,
        "provider_tool_call_id": "call_read", "tool_name": "read", "arguments": {},
        "status": "requested", "result": None, "result_sha256": None, "error_code": None,
        "created_at": now, "updated_at": now, "completed_at": None,
    }

    def write():
        if status == "requested":
            return store.request_candidate_workspace_tool_invocation(invocation_row=request)
        return store.finish_candidate_workspace_tool_invocation(
            invocation_id=request["invocation_id"], status=status,
            result={"ok": True} if status == "completed" else None,
            error_code="assistant_workspace_tool_failed" if status == "failed" else None,
        )

    principal = PrincipalContext(tenant_id=tenant_id, user_id="cand", actor_type="candidate_session", roles=("candidate",))
    with with_principal(principal):
        store.request_candidate_workspace_tool_invocation(invocation_row=request)
        receipt = write()
        events = store.session_events.get(session_id)
        assert write() == receipt
        assert store.session_events.get(session_id) == events
        # A visible invocation from another session must fail identity validation.
        second_session_id = _seed_session(owner_engine, tenant_id)
        with pytest.raises(CandidateWorkspaceToolEffectError, match="assistant_turn_state_malformed"):
            store.request_candidate_workspace_tool_invocation(invocation_row={**request, "session_id": second_session_id})

    with with_principal(PrincipalContext(
        tenant_id=other_tenant_id, user_id="cand", actor_type="candidate_session", roles=("candidate",),
    )):
        with pytest.raises(CandidateWorkspaceToolEffectError, match="assistant_turn_state_malformed"):
            write()
        # Knowing a victim's session ID cannot create a receipt in that session.
        with pytest.raises(CandidateWorkspaceToolEffectError, match="assistant_turn_state_malformed"):
            store.request_candidate_workspace_tool_invocation(invocation_row={
                **request, "invocation_id": str(uuid4()), "tenant_id": other_tenant_id,
            })
        assert store.session_events.get(other_session_id, []) == []

    with with_principal(principal):
        assert store.candidate_workspace_tool_invocations[request["invocation_id"]] == receipt
        assert store.session_events.get(session_id) == events


def test_tool_request_guard_reads_only_its_tenant_and_session(owner_engine, runtime_engine):
    tenant_id = f"tenant_guard_{uuid4().hex[:8]}"
    other_tenant_id = f"tenant_guard_{uuid4().hex[:8]}"
    session_id = _seed_session(owner_engine, tenant_id)
    same_tenant_session_id = _seed_session(owner_engine, tenant_id)
    other_session_id = _seed_session(owner_engine, other_tenant_id)
    factory = _factory(runtime_engine)
    store = SQLStore(session_factory=factory, tenant_session_factory=factory)
    turn_id = str(uuid4())
    terminal = build_stream_events([{
        "event_type": "assistant_turn_failed",
        "payload": {"actor_type": "assistant", "assistant_turn_id": turn_id,
                    "request_message_id": "request", "error_code": "assistant_turn_orphaned"},
        "producer_event_id": f"assistant-turn-terminal:{turn_id}",
    }], producer="assistant")
    for tenant, sid in ((tenant_id, same_tenant_session_id), (other_tenant_id, other_session_id)):
        with with_principal(PrincipalContext(tenant_id=tenant, user_id="cand", actor_type="candidate_session", roles=("candidate",))):
            store.session_events.append_batch(sid, terminal)
    now = datetime.now(timezone.utc)
    request = {
        "invocation_id": str(uuid4()), "tenant_id": tenant_id, "session_id": session_id,
        "assistant_turn_id": turn_id, "request_message_id": "request", "step_index": 0,
        "provider_tool_call_id": "call_read", "tool_name": "read", "arguments": {},
        "status": "requested", "result": None, "result_sha256": None, "error_code": None,
        "created_at": now, "updated_at": now, "completed_at": None,
    }
    seen = []
    principal = PrincipalContext(tenant_id=tenant_id, user_id="cand", actor_type="candidate_session", roles=("candidate",))
    with with_principal(principal):
        store.request_candidate_workspace_tool_invocation(invocation_row=request, guard=seen.append)
        assert seen == [[]]
        seen.clear()
        with pytest.raises(CandidateWorkspaceToolEffectError, match="assistant_turn_state_malformed"):
            store.request_candidate_workspace_tool_invocation(
                invocation_row={**request, "invocation_id": str(uuid4()), "session_id": other_session_id},
                guard=seen.append,
            )
        assert seen == []
    with with_principal(PrincipalContext(tenant_id=other_tenant_id, user_id="cand", actor_type="candidate_session", roles=("candidate",))):
        assert store.candidate_workspace_tool_invocations.values_where(session_id=other_session_id) == []
        assert len(store.session_events.get(other_session_id)) == 1


def test_failed_turn_closes_only_its_requested_invocations(owner_engine, runtime_engine):
    tenant_id = f"tenant_turn_{uuid4().hex[:8]}"
    other_tenant_id = f"tenant_turn_{uuid4().hex[:8]}"
    session_id = _seed_session(owner_engine, tenant_id)
    other_session_id = _seed_session(owner_engine, other_tenant_id)
    same_tenant_session_id = _seed_session(owner_engine, tenant_id)
    factory = _factory(runtime_engine)
    store = SQLStore(session_factory=factory, tenant_session_factory=factory)
    turn_id = str(uuid4())
    now = datetime.now(timezone.utc)

    def request(target_session_id, step_index, assistant_turn_id=turn_id):
        return store.request_candidate_workspace_tool_invocation(invocation_row={
            "invocation_id": str(uuid4()), "tenant_id": tenant_id, "session_id": target_session_id,
            "assistant_turn_id": assistant_turn_id, "request_message_id": "request", "step_index": step_index,
            "provider_tool_call_id": f"call_{step_index}", "tool_name": "read", "arguments": {},
            "status": "requested", "result": None, "result_sha256": None, "error_code": None,
            "created_at": now, "updated_at": now, "completed_at": None,
        })

    terminal = build_stream_events([{
        "event_type": "assistant_turn_failed",
        "payload": {"actor_type": "assistant", "assistant_turn_id": turn_id,
                    "request_message_id": "request", "error_code": "assistant_turn_provider_unavailable"},
        "producer_event_id": f"assistant-turn-terminal:{turn_id}",
    }], producer="assistant")
    principal = PrincipalContext(tenant_id=tenant_id, user_id="cand", actor_type="candidate_session", roles=("candidate",))
    with with_principal(principal):
        pending = [request(session_id, step) for step in (0, 1)]
        completed = request(session_id, 2)
        completed = store.finish_candidate_workspace_tool_invocation(
            invocation_id=completed["invocation_id"], status="completed", result={"ok": True},
        )
        failed = request(session_id, 3)
        failed = store.finish_candidate_workspace_tool_invocation(
            invocation_id=failed["invocation_id"], status="failed", error_code="assistant_workspace_tool_failed",
        )
        untouched = [completed, failed, request(session_id, 0, str(uuid4())), request(same_tenant_session_id, 4)]
        before = store.candidate_workspace_tool_invocations.values_where(session_id=session_id)
        before_events = store.session_events.get(session_id)

    with with_principal(PrincipalContext(
        tenant_id=other_tenant_id, user_id="cand", actor_type="candidate_session", roles=("candidate",),
    )):
        # Matching a victim turn ID in an owned session must not close its receipts.
        assert store.session_events.append_batch(other_session_id, terminal) == 1
        with pytest.raises(DBAPIError):
            store.session_events.append_batch(session_id, terminal)

    with with_principal(principal):
        assert store.candidate_workspace_tool_invocations.values_where(session_id=session_id) == before
        assert store.session_events.get(session_id) == before_events
        assert store.session_events.append_batch(session_id, terminal) == 1
        for row in pending:
            closed = store.candidate_workspace_tool_invocations[row["invocation_id"]]
            assert closed["status"] == "failed"
            assert closed["error_code"] == "assistant_turn_provider_unavailable"
            assert closed["completed_at"] is not None
            assert closed["result"] is closed["result_sha256"] is None
        for row in untouched:
            assert store.candidate_workspace_tool_invocations[row["invocation_id"]] == row
        events = store.session_events.get(session_id)
        assert [item["event_type"] for item in events[-3:]] == [
            "assistant_workspace_tool_failed", "assistant_workspace_tool_failed", "assistant_turn_failed",
        ]
        assert [item["payload"]["step_index"] for item in events[-3:-1]] == [0, 1]
        assert [item["stream_position"] for item in events] == list(range(1, len(events) + 1))
        rows = store.candidate_workspace_tool_invocations.values_where(session_id=session_id)
        assert store.session_events.append_batch(session_id, terminal) == 0
        assert store.session_events.get(session_id) == events
        assert store.candidate_workspace_tool_invocations.values_where(session_id=session_id) == rows


@pytest.mark.parametrize("finish_path", ["finish", "shell", "changeset", "failed_changeset"])
def test_tool_closeout_racing_failed_turn_is_tenant_scoped_and_deadlock_free(
    owner_engine, runtime_engine, finish_path,
):
    tenant_id = f"tenant_race_{uuid4().hex[:8]}"
    session_id = _seed_session(owner_engine, tenant_id)
    factory = _factory(runtime_engine)
    # Both writers lock the session row before locking the invocation row.
    finisher = SQLStore(session_factory=factory, tenant_session_factory=factory)
    closer = SQLStore(session_factory=factory, tenant_session_factory=factory)
    principal = PrincipalContext(tenant_id=tenant_id, user_id="cand", actor_type="candidate_session", roles=("candidate",))
    now = datetime.now(timezone.utc)
    request = {
        "invocation_id": str(uuid4()), "tenant_id": tenant_id, "session_id": session_id,
        "assistant_turn_id": str(uuid4()), "request_message_id": "request", "step_index": 0,
        "provider_tool_call_id": "call_race",
        "tool_name": {"finish": "read", "shell": "shell"}.get(finish_path, "write"),
        "arguments": {}, "status": "requested", "result": None, "result_sha256": None,
        "error_code": None, "created_at": now, "updated_at": now, "completed_at": None,
    }

    def finish():
        if finish_path == "finish":
            return finisher.finish_candidate_workspace_tool_invocation(
                invocation_id=request["invocation_id"], status="completed", result={"ok": True},
            )
        if finish_path == "shell":
            return finisher.complete_candidate_workspace_shell_tool_invocation(
                invocation_row=request, staged_outputs=[], result={"ok": True},
            )
        if finish_path == "changeset":
            return finisher.complete_candidate_workspace_changeset_tool_invocation(
                invocation_row=request, changeset_id=str(uuid4()), summary="", rationale="",
                operations=[], supersede_pending=False, instruction_length=0, compiled_sha256="0" * 64,
            )
        return finisher.fail_candidate_workspace_changeset_tool_invocation(
            invocation_row=request, error_code="assistant_workspace_tool_failed",
            instruction_length=0, turn_persona_payload={},
        )

    with with_principal(principal):
        requested = finisher.request_candidate_workspace_tool_invocation(invocation_row=request)
        before = finisher.session_events.get(session_id)
    with with_principal(PrincipalContext(
        tenant_id=f"tenant_other_{uuid4().hex[:8]}", user_id="cand", actor_type="candidate_session", roles=("candidate",),
    )):
        with pytest.raises(CandidateWorkspaceToolEffectError, match="assistant_turn_state_malformed"):
            finish()
    with with_principal(principal):
        assert finisher.candidate_workspace_tool_invocations[request["invocation_id"]] == requested
        assert finisher.session_events.get(session_id) == before

    session_locked, finish_lock_attempted = Event(), Event()

    def hold_session(_events):
        session_locked.set()
        assert finish_lock_attempted.wait(timeout=10)

    def observe_lock(_conn, _cursor, statement, _parameters, _context, _executemany):
        if session_locked.is_set() and "FROM sessions" in statement and "FOR UPDATE" in statement:
            finish_lock_attempted.set()

    terminal = build_stream_events([{
        "event_type": "assistant_turn_failed",
        "payload": {"actor_type": "assistant", "assistant_turn_id": request["assistant_turn_id"],
                    "request_message_id": "request", "error_code": "assistant_turn_orphaned"},
        "producer_event_id": f"assistant-turn-terminal:{request['assistant_turn_id']}",
    }], producer="assistant")

    def close_turn():
        with with_principal(principal):
            return closer.session_events.append_batch(session_id, terminal, guard=hold_session)

    def finish_turn():
        with with_principal(principal):
            try:
                return finish()
            except CandidateWorkspaceToolEffectError as exc:
                # Expiry owns the receipt; a late, different outcome is refused.
                assert str(exc) == "assistant_turn_state_malformed"

    event.listen(runtime_engine, "before_cursor_execute", observe_lock)
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            closing = executor.submit(close_turn)
            assert session_locked.wait(timeout=10)
            finishing = executor.submit(finish_turn)
            assert closing.result(timeout=15) == 1
            finishing.result(timeout=15)
    finally:
        event.remove(runtime_engine, "before_cursor_execute", observe_lock)
    with with_principal(principal):
        receipt = finisher.candidate_workspace_tool_invocations[request["invocation_id"]]
        assert receipt["status"] == "failed"
        assert receipt["error_code"] == "assistant_turn_orphaned"
        events = finisher.session_events.get(session_id)
        assert [item["event_type"] for item in events] == [
            "assistant_workspace_tool_requested", "assistant_workspace_tool_failed", "assistant_turn_failed",
        ]
        assert [item["stream_position"] for item in events] == [1, 2, 3]
