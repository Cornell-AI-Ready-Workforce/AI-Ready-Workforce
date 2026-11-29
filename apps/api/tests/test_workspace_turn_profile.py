"""Resource budgets at the assistant HTTP/provider boundary (#409, #403)."""
import json
import traceback
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import UUID

import anyio
import pytest
from psycopg.errors import LockNotAvailable, QueryCanceled
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError, OperationalError, PendingRollbackError, TimeoutError

from app.db.session import engine
from app.providers.registry import invalidate_tenant_provider_cache
from app.services.candidate_workspace import workspace_service
from test_assistant_persona_v3 import _v3_session
from workspace_turn_helpers import _post_message


def test_turn_offload_preserves_context_and_waits_on_cancellation(client, monkeypatch):
    from app.api.v1.endpoints import candidate_workspace as endpoint
    from app.core import principal_context, request_context, telemetry
    from app.core.security import UserContext
    from app.providers import litellm_provider, llm_call_context
    from app.schemas.workspace import CandidateWorkspaceAssistantTurnRequest

    session_id = UUID(str(_v3_session().id))
    principal = principal_context.PrincipalContext(
        tenant_id="tenant_a", user_id="candidate_1", actor_type="candidate_session", roles=("candidate",),
    )
    context = {
        principal_context._current_principal_var: principal,
        request_context._request_id_var: "offload-context",
        request_context.poll_database_work: True,
        telemetry._job_type: "score",
        llm_call_context.current_llm_call_attempt: llm_call_context.LLMCallAttempt(hedge_role="primary"),
        litellm_provider._current_completion_context: object(),
    }
    release = Event()
    outcome = {"kind": "cancelled", "turn_id": "test"}

    async def exercise():
        entered = anyio.Event()
        completed = []
        limiter = anyio.CapacityLimiter(1)
        monkeypatch.setattr(endpoint, "_ASSISTANT_TURN_LIMITER", limiter)

        def turn(**kwargs):
            assert all(variable.get() == value for variable, value in context.items())
            anyio.from_thread.run_sync(entered.set)
            assert release.wait(timeout=10)
            return outcome

        monkeypatch.setattr(endpoint, "run_candidate_workspace_assistant_turn", turn)

        async def request():
            completed.append(await endpoint.post_workspace_assistant_turn(
                session_id, CandidateWorkspaceAssistantTurnRequest(request_message_id="test"),
                UserContext(organization_id="tenant_a", org_slug="tenant-a", user_id="candidate_1", role="candidate"),
            ))

        tokens = [(variable, variable.set(value)) for variable, value in context.items()]
        try:
            async with anyio.create_task_group() as group:
                group.start_soon(request)
                await entered.wait()
                assert limiter.borrowed_tokens == 1
                group.cancel_scope.cancel()
                release.set()
            assert completed == [outcome]
            assert limiter.borrowed_tokens == 0
        finally:
            release.set()
            for variable, token in reversed(tokens):
                variable.reset(token)

    anyio.run(exercise)


def test_disconnect_does_not_abandon_a_running_turn(client, candidate_headers, monkeypatch):
    from app.main import app

    session_id = str(_v3_session().id)
    message_id = _post_message(client, candidate_headers, session_id, "Check the sources.")
    release = Event()

    async def exercise():
        entered = anyio.Event()
        disconnected = anyio.Event()
        body = json.dumps({"request_message_id": message_id}).encode()
        sent_body = False

        def completion(**kwargs):
            anyio.from_thread.run_sync(entered.set)
            assert release.wait(timeout=10)
            return {"choices": [{"message": {"content": "Done."}}]}

        async def receive():
            nonlocal sent_body
            if not sent_body:
                sent_body = True
                return {"type": "http.request", "body": body, "more_body": False}
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            pass

        monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
        invalidate_tenant_provider_cache("tenant_a")
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "scheme": "http",
            "method": "POST", "path": f"/v1/sessions/{session_id}/workspace/assistant/turn",
            "query_string": b"", "root_path": "", "server": ("testserver", 80), "client": ("testclient", 50000),
            "headers": [(b"authorization", candidate_headers["Authorization"].encode()), (b"content-type", b"application/json")],
        }
        try:
            with anyio.fail_after(10):
                async with anyio.create_task_group() as group:
                    group.start_soon(app, scope, receive, send)
                    await entered.wait()
                    disconnected.set()
                    await anyio.lowlevel.checkpoint()
                    release.set()
        finally:
            release.set()

    anyio.run(exercise)
    messages = workspace_service.list_messages(session_id)
    assert [message["role"] for message in messages] == ["candidate", "assistant"]
    assert messages[-1]["body"] == "Done."


def test_slow_turns_leave_progress_poll_threads_available(client, candidate_headers, monkeypatch):
    from app.core.principal_context import get_current_principal
    from app.core.request_context import get_request_id, poll_database_work

    requests = []
    for _ in range(3):
        session_id = str(_v3_session().id)
        message_id = _post_message(client, candidate_headers, session_id, "Check the sources.")
        requests.append((session_id, message_id))
    entered = Barrier(4)
    release = Event()

    def completion(**kwargs):
        principal = get_current_principal()
        assert principal.tenant_id == "tenant_a"
        assert principal.user_id == "candidate_1"
        assert get_request_id() == "slow-turn-profile"
        assert poll_database_work.get() is False
        entered.wait(timeout=10)
        assert release.wait(timeout=15)
        return {"choices": [{"message": {"content": "Done."}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")

    async def limit_threads():
        limiter = anyio.to_thread.current_default_thread_limiter()
        limiter.total_tokens = 3
        return limiter

    # All HTTP requests must share one event loop and its default limiter.
    with client, ThreadPoolExecutor(max_workers=4) as executor:
        limiter = client.portal.call(limit_threads)
        turns = [executor.submit(client.post,
                                 f"/v1/sessions/{sid}/workspace/assistant/turn",
                                 headers={**candidate_headers, "X-Request-Id": "slow-turn-profile"},
                                 json={"request_message_id": mid}) for sid, mid in requests]
        try:
            entered.wait(timeout=10)
            poll = executor.submit(client.get, f"/v1/sessions/{requests[0][0]}/workspace/progress",
                                   headers=candidate_headers)
            response = poll.result(timeout=2)
            assert response.status_code == 200, response.text
            assert limiter.borrowed_tokens == 0
        finally:
            release.set()
        assert all(turn.result(timeout=10).status_code == 201 for turn in turns)


@pytest.mark.parametrize("queue_seconds", [0.0, 510.0])
def test_turn_deadline_includes_limiter_queue(client, candidate_headers, monkeypatch, queue_seconds):
    from anyio import wait_all_tasks_blocked
    from app.api.v1.endpoints import candidate_workspace as endpoint
    from app.core.security import UserContext
    from app.providers.contracts import AssistantTurnTextProviderOutput
    from app.providers.litellm_provider import LiteLLMProvider
    from app.schemas.workspace import CandidateWorkspaceAssistantTurnRequest
    from app.services import candidate_workspace_assistant_turn as turn_service

    session_id = UUID(str(_v3_session().id))
    message_id = _post_message(client, candidate_headers, str(session_id), "Check the sources.")
    clock = [0.0]
    budgets = []
    monkeypatch.setattr(endpoint, "monotonic", lambda: clock[0], raising=False)
    monkeypatch.setattr(turn_service, "monotonic", lambda: clock[0])

    def completion(self, *args, retry_policy, **kwargs):
        budgets.append(retry_policy.remaining_seconds())
        return AssistantTurnTextProviderOutput(kind="assistant_message", content="Done.",
                                               model="fake", provider="fake", latency_ms=1)

    monkeypatch.setattr(LiteLLMProvider, "workspace_turn", completion)
    invalidate_tenant_provider_cache("tenant_a")

    async def exercise():
        limiter = anyio.CapacityLimiter(16)
        monkeypatch.setattr(endpoint, "_ASSISTANT_TURN_LIMITER", limiter)
        borrowers = [object() for _ in range(16)]
        for borrower in borrowers:
            await limiter.acquire_on_behalf_of(borrower)

        async def request():
            result = await endpoint.post_workspace_assistant_turn(
                session_id, CandidateWorkspaceAssistantTurnRequest(request_message_id=message_id),
                UserContext(organization_id="tenant_a", org_slug="tenant-a", user_id="candidate_1", role="candidate"),
            )
            assert result["kind"] == "assistant_message"

        async with anyio.create_task_group() as group:
            group.start_soon(request)
            await wait_all_tasks_blocked()
            assert limiter.statistics().tasks_waiting == 1
            clock[0] += queue_seconds
            for borrower in borrowers:
                limiter.release_on_behalf_of(borrower)
        assert limiter.borrowed_tokens == 0

    anyio.run(exercise)
    assert budgets == [480.0 - queue_seconds]


def _inject_turn_failure(patches, stage, fail):
    from app.providers.contracts import AssistantTurnTextProviderOutput
    from app.providers.litellm_provider import LiteLLMProvider
    from app.services import candidate_workspace_assistant_turn as turn_service
    from app.services.ai_assistant_tools import ai_assistant_host

    calls = []
    if stage == "setup":
        patches.setattr(turn_service, "prepare_assistant_interaction", fail)
    elif stage == "tool":
        handle = ai_assistant_host.handle_tool_call

        def completion(**kwargs):
            calls.append("model")
            return {"choices": [{"message": {"tool_calls": [{
                "id": "fault-glob", "type": "function", "function": {
                    "name": "glob", "arguments": json.dumps({"pattern": "sources/*"}),
                },
            }]}}]}

        def tool(**kwargs):
            if kwargs["tool_name"] == "glob":
                calls.append("tool")
                return fail(**kwargs)
            return handle(**kwargs)

        patches.setattr("app.providers.litellm_provider._default_completion_fn", completion)
        patches.setattr(ai_assistant_host, "handle_tool_call", tool)
    else:
        def continuation(*args, **kwargs):
            calls.append("model")
            if len(calls) == 2:
                return fail(*args, **kwargs)
            return AssistantTurnTextProviderOutput(kind="assistant_message", content="Done.",
                                                   model="fake", provider="fake", latency_ms=1, finish_reason="length")

        patches.setattr(LiteLLMProvider, "workspace_turn", continuation)
    invalidate_tenant_provider_cache("tenant_a")
    return calls


def _database_error_with_sqlstate(sqlstate):
    cause = RuntimeError("private driver detail")
    cause.sqlstate = sqlstate
    return OperationalError("private SQL", {"private": "parameter"}, cause)


@pytest.mark.parametrize("stage,failure_write_breaks,failure,code,sqlstate", [
    ("setup", False, failure, code, sqlstate) for failure, code, sqlstate in [
        (TimeoutError("private pool detail"), "database_pool_timeout", "unknown"),
        (OperationalError("private SQL", {}, QueryCanceled()), "database_statement_timeout", "57014"),
        (OperationalError("private SQL", {}, LockNotAvailable()), "database_lock_timeout", "55P03"),
        (OperationalError("private SQL", {"private": "parameter"}, RuntimeError("private connection failure")),
         "assistant_turn_provider_unavailable", "unknown"),
        (IntegrityError("private SQL", {}, RuntimeError("private constraint failure")), "assistant_turn_provider_unavailable", "unknown"),
        (PendingRollbackError("private rollback detail"), "assistant_turn_provider_unavailable", "unknown"),
        (_database_error_with_sqlstate("08006"), "assistant_turn_provider_unavailable", "08006"),
        (_database_error_with_sqlstate("private driver state"), "assistant_turn_provider_unavailable", "unknown"),
    ]
] + [
    (stage, False, failure, code, "unknown")
    for stage in ("tool", "continuation") for failure, code in [
        (TimeoutError("private pool detail"), "database_pool_timeout"),
        (IntegrityError("private SQL", {}, RuntimeError("private constraint failure")), "assistant_turn_provider_unavailable"),
    ]
] + [
    (stage, True, TimeoutError("private pool detail"), "database_pool_timeout", "unknown")
    for stage in ("setup", "tool", "continuation")
] + [
    ("setup", True, IntegrityError("private SQL", {}, RuntimeError("private constraint failure")),
     "assistant_turn_provider_unavailable", "unknown"),
])
def test_turn_database_errors_keep_database_envelope(
    client, candidate_headers, monkeypatch, caplog, stage, failure_write_breaks, failure, code, sqlstate,
):
    from app.services import candidate_workspace_assistant_turn as turn_service

    session_id = str(_v3_session().id)
    message_id = _post_message(client, candidate_headers, session_id, "Check the sources.")

    def fail(*args, **kwargs):
        raise failure

    failed_write_attempts = []
    append_event = turn_service._append_event

    def fail_terminal_write(session_id, event_type, *args, **kwargs):
        if event_type == "assistant_turn_failed":
            failed_write_attempts.append(event_type)
            # A different database code proves the original failure survives.
            if code == "database_pool_timeout":
                raise OperationalError("private cleanup SQL", {}, QueryCanceled())
            raise TimeoutError("private cleanup pool detail")
        return append_event(session_id, event_type, *args, **kwargs)

    with monkeypatch.context() as patches:
        if failure_write_breaks:
            patches.setattr(turn_service, "_append_event", fail_terminal_write)
        calls = _inject_turn_failure(patches, stage, fail)
        response = client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn",
                               headers={**candidate_headers, "X-Request-Id": "database-turn"},
                               json={"request_message_id": message_id})
    assert response.status_code == 503, response.text
    if code.startswith("database_"):
        assert response.headers["Retry-After"] == "1"
    assert response.json() == {"detail": code, "error_code": code, "error_detail": code,
                               "request_id": "database-turn"}
    assert "private" not in caplog.text
    assert not any(record.exc_info for record in caplog.records if record.name == turn_service.__name__)
    primary_logs = [record for record in caplog.records if record.name == turn_service.__name__
                    and "provider" in record.message]
    assert len(primary_logs) == 1
    assert f"exception_class={type(failure).__name__} sqlstate={sqlstate}" in primary_logs[0].message
    assert primary_logs[0].tenant_id == "tenant_a"
    assert primary_logs[0].session_id == session_id
    if stage == "tool":
        assert calls == ["model", "tool"]
    cleanup_logs = [record for record in caplog.records
                    if record.message.startswith("candidate workspace assistant failure recording failed")]
    assert len(cleanup_logs) == int(failure_write_breaks)
    if failure_write_breaks:
        record = cleanup_logs[0]
        assert record.exc_info is None
        diagnostics = ("exception_class=OperationalError sqlstate=57014" if code == "database_pool_timeout"
                       else "exception_class=TimeoutError sqlstate=unknown")
        assert diagnostics in record.message
        assert record.tenant_id == "tenant_a"
        assert record.session_id == session_id
    conversation = client.get(f"/v1/sessions/{session_id}/workspace/conversation", headers=candidate_headers)
    assert conversation.status_code == 200, conversation.text
    failures = [item for item in conversation.json()["items"] if item["kind"] == "assistant_failure"]
    if failure_write_breaks:
        assert failed_write_attempts == ["assistant_turn_failed"]
        assert failures == []
        return

    assert len(failures) == 1
    assert failures[0]["request_message_id"] == message_id
    assert failures[0]["can_retry"] is True
    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn",
                        lambda **kwargs: {"choices": [{"message": {"content": "Done."}}]})
    invalidate_tenant_provider_cache("tenant_a")
    # Neither a fresh request nor Retry needs Stop or an advanced recovery clock.
    new_message_id = _post_message(client, candidate_headers, session_id, "Check again.")
    for request in [
        {"request_message_id": new_message_id},
        {"request_message_id": message_id, "retry_of_assistant_turn_id": failures[0]["assistant_turn_id"]},
    ]:
        recovered = client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn",
                                headers=candidate_headers, json=request)
        assert recovered.status_code == 201, recovered.text


@pytest.mark.parametrize("failure", [RuntimeError("private provider detail"),
                                   IntegrityError("private SQL", {}, RuntimeError("private constraint detail"))])
def test_setup_failure_preserves_in_progress(client, candidate_headers, monkeypatch, caplog, failure):
    from app.repositories.runtime import session_repository
    from app.services.candidate_workspace_turn import events
    from app.services.candidate_workspace_turn import lifecycle

    session_id = _v3_session().id
    active_message = _post_message(client, candidate_headers, str(session_id), "Check the sources.")
    message_id = _post_message(client, candidate_headers, str(session_id), "Check again.")
    events._append_event(session_id, "assistant_turn_started", {
        "actor_type": "assistant", "candidate_id": "candidate_1",
        "assistant_turn_id": lifecycle._original_assistant_turn_id(session_id, active_message),
        "request_message_id": active_message,
    })
    before = session_repository.list_events(session_id)

    def fail(*args, **kwargs):
        raise failure

    _inject_turn_failure(monkeypatch, "setup", fail)
    response = client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn",
                           headers=candidate_headers, json={"request_message_id": message_id})
    assert response.status_code == 409, response.text
    assert response.json()["error_code"] == "assistant_turn_in_progress"
    assert session_repository.list_events(session_id) == before
    assert "failure recording failed" not in caplog.text


@pytest.mark.parametrize("stage", ["tool", "continuation"])
def test_turn_failure_survives_cancel_check_database_error(client, candidate_headers, monkeypatch, caplog, stage):
    from fastapi.testclient import TestClient
    from app.services import candidate_workspace_assistant_turn as turn_service
    from app.repositories.runtime import session_repository

    session_id = _v3_session().id
    message_id = _post_message(client, candidate_headers, str(session_id), "Check the sources.")
    list_events = session_repository.list_events
    stop_state = session_repository.assistant_turn_stop_state
    cancel_read_pending = False
    failed_reads = []

    def fail(*args, **kwargs):
        nonlocal cancel_read_pending
        cancel_read_pending = True
        raise _database_error_with_sqlstate("08006")

    def fail_cancel_read(target_session_id, *args, **kwargs):
        nonlocal cancel_read_pending
        if cancel_read_pending:
            cancel_read_pending = False
            failed_reads.append(target_session_id)
            raise OperationalError("private cancel SQL", {"private": "cancel parameter"},
                                   RuntimeError("private cancel driver detail"))
        return stop_state(target_session_id, *args, **kwargs)

    monkeypatch.setattr(session_repository, "assistant_turn_stop_state", fail_cancel_read)
    calls = _inject_turn_failure(monkeypatch, stage, fail)
    response = TestClient(client.app, raise_server_exceptions=False).post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers={**candidate_headers, "X-Request-Id": "cancel-read-failure"},
        json={"request_message_id": message_id},
    )
    assert failed_reads == [session_id]
    assert calls == (["model", "tool"] if stage == "tool" else ["model", "model"])
    assert response.status_code == 503, response.text
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {
        "detail": "assistant_turn_provider_unavailable", "error_code": "assistant_turn_provider_unavailable",
        "error_detail": "assistant_turn_provider_unavailable", "request_id": "cancel-read-failure",
    }
    failures = [event for event in list_events(session_id) if event["event_type"] == "assistant_turn_failed"]
    assert len(failures) == 1
    assert failures[0]["payload"]["request_message_id"] == message_id
    assert failures[0]["payload"]["error_code"] == "assistant_turn_provider_unavailable"
    primary_logs = [record for record in caplog.records if record.name == turn_service.__name__
                    and "provider" in record.message]
    assert len(primary_logs) == 1
    assert "exception_class=OperationalError sqlstate=08006" in primary_logs[0].message
    for record in caplog.records:
        assert not record.exc_info
        assert "private" not in repr(record.__dict__)
    assert "[SQL:" not in caplog.text
    assert "[parameters:" not in caplog.text


@pytest.mark.parametrize("stage", ["tool", "continuation"])
def test_turn_failure_preserves_malformed_cancel_state(client, candidate_headers, monkeypatch, caplog, stage):
    from app.repositories.runtime import session_repository
    from app.services.candidate_workspace_turn import events
    from app.services.candidate_workspace_turn import lifecycle

    session_id = _v3_session().id
    message_id = _post_message(client, candidate_headers, str(session_id), "Check the sources.")

    def fail(*args, **kwargs):
        events._append_event(session_id, "assistant_turn_cancelled", {
            "assistant_turn_id": lifecycle._original_assistant_turn_id(session_id, message_id),
            "request_message_id": "wrong-message", "stage": "endpoint",
            "cancelled_at": lifecycle._now_utc().isoformat(),
        })
        raise IntegrityError("private SQL", {}, RuntimeError("private constraint detail"))

    _inject_turn_failure(monkeypatch, stage, fail)
    response = client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn",
                           headers=candidate_headers, json={"request_message_id": message_id})
    assert response.status_code == 409, response.text
    assert response.json()["error_code"] == "assistant_turn_state_malformed"
    assert not any(event["event_type"] == "assistant_turn_failed"
                   for event in session_repository.list_events(session_id))
    assert "failure recording failed" not in caplog.text


@pytest.mark.parametrize("stage", ["setup", "tool", "continuation"])
@pytest.mark.parametrize("cancel_at", ["fault", "terminal_write"])
def test_turn_database_error_preserves_stop(client, candidate_headers, monkeypatch, stage, cancel_at):
    from app.services import candidate_workspace_assistant_turn as turn_service

    session_id = str(_v3_session().id)
    message_id = _post_message(client, candidate_headers, session_id, "Check the sources.")
    turn_url = f"/v1/sessions/{session_id}/workspace/assistant/turn"
    cancellations = []

    def cancel():
        response = client.post(f"{turn_url}/cancel", headers=candidate_headers,
                               json={"request_message_id": message_id})
        assert response.status_code == 200, response.text
        cancellations.append(response.json())

    def fail(*args, **kwargs):
        if cancel_at == "fault":
            cancel()
        raise OperationalError("private SQL", {}, QueryCanceled())

    append_event = turn_service._append_event

    def cancel_before_terminal(session_id, event_type, *args, **kwargs):
        if event_type == "assistant_turn_failed":
            cancel()
        return append_event(session_id, event_type, *args, **kwargs)

    if cancel_at == "terminal_write":
        monkeypatch.setattr(turn_service, "_append_event", cancel_before_terminal)
    _inject_turn_failure(monkeypatch, stage, fail)
    response = client.post(turn_url, headers=candidate_headers, json={"request_message_id": message_id})
    assert response.status_code == 201, response.text
    assert response.json()["kind"] == "cancelled"
    assert response.json()["turn_id"] == cancellations[0]["turn_id"]
    from app.repositories.runtime import session_repository
    events = session_repository.list_events(UUID(session_id))
    assert not any(event["event_type"] == "assistant_turn_failed" for event in events)


@pytest.mark.parametrize("persona", ["legacy", "generic_v3"])
def test_setup_failure_preserves_concurrent_completed_outcome(client, candidate_headers, monkeypatch, persona):
    from app.services import candidate_workspace_assistant_turn as turn_service
    from app.repositories.runtime import session_repository
    from workspace_turn_helpers import _session

    session_id = str(_v3_session().id) if persona == "generic_v3" else _session()
    message_id = _post_message(client, candidate_headers, session_id, "Check the sources.")
    turn_url = f"/v1/sessions/{session_id}/workspace/assistant/turn"
    prepare = turn_service.prepare_assistant_interaction
    completed = []
    completed_events = []

    def complete_then_fail(*args, **kwargs):
        with monkeypatch.context() as patches:
            patches.setattr(turn_service, "prepare_assistant_interaction", prepare)
            response = client.post(turn_url, headers=candidate_headers, json={"request_message_id": message_id})
            assert response.status_code == 201, response.text
            completed.append(response.json())
            completed_events.extend(session_repository.list_events(session_id))
        raise OperationalError("private SQL", {}, QueryCanceled())

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn",
                        lambda **kwargs: {"choices": [{"message": {"content": "Done."}}]})
    invalidate_tenant_provider_cache("tenant_a")
    monkeypatch.setattr(turn_service, "prepare_assistant_interaction", complete_then_fail)
    response = client.post(turn_url, headers=candidate_headers, json={"request_message_id": message_id})
    assert response.status_code == 201, response.text
    assert response.json() == completed[0]
    assert session_repository.list_events(session_id) == completed_events


@pytest.mark.parametrize("extra_steps", [0, 1])
def test_turn_query_budget_and_connection_release(client, candidate_headers, monkeypatch, extra_steps):
    session_id = str(_v3_session().id)
    for index in range(7):
        workspace_service.create_artifact(session_id=session_id, title=f"Source {index}",
                                          artifact_type="md", status="source", content=f"Source {index}.",
                                          created_by_actor="system")
    message_id = _post_message(client, candidate_headers, session_id, "Check the sources.")
    statements = []
    calls = []

    def completion(**kwargs):
        assert engine.pool.checkedout() == 0
        calls.append(json.dumps(kwargs, ensure_ascii=False).encode())
        if len(calls) <= extra_steps:
            message = {"tool_calls": [{"id": "profile-glob", "type": "function", "function": {
                "name": "glob", "arguments": json.dumps({"pattern": "sources/*"}),
            }}]}
        else:
            message = {"content": "Done."}
        return {"choices": [{"finish_reason": "stop", "message": message}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")

    def count(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        response = client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn",
                               headers=candidate_headers, json={"request_message_id": message_id})
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert response.status_code == 201, response.text
    assert len(calls) == extra_steps + 1
    # Each tool request also checks the terminal under the session lock (#422).
    assert len(statements) <= 103 + 46 * extra_steps


def test_assistant_turn_statement_budget_and_bounded_cancel_checks(client, candidate_headers, monkeypatch):
    from workspace_turn_helpers import _session as assistant_session

    session_id = assistant_session()
    message = workspace_service.append_message(
        session_id=session_id, role="candidate", body="Check the current work.", created_by_actor="candidate",
    )
    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn",
                        lambda **kw: {"choices": [{"message": {"content": "Checked."}}]})
    invalidate_tenant_provider_cache("tenant_a")
    statements, cancellation_statements = [], []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)
        if "check_cancelled" in {frame.name for frame in traceback.extract_stack()}:
            cancellation_statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        response = client.post(
            f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
            json={"request_message_id": message["message_id"]},
        )
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert response.status_code == 201, response.text
    assert response.json()["outcome"] == "completed"
    full_reads = sum("event_logs.payload AS event_logs_payload" in sql or
                     sql.startswith("SELECT event_logs.id, event_logs.tenant_id") for sql in cancellation_statements)
    assert len(statements) <= 330
    assert cancellation_statements
    assert full_reads == 0
    assert any("EXISTS" in sql for sql in cancellation_statements)
