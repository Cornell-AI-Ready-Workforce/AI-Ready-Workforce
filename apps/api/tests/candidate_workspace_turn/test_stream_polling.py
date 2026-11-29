"""Transient database faults during stored-state polling must not stop model work."""

import asyncio
from contextvars import ContextVar

import pytest
from sqlalchemy import event
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.db.session import engine
from app.providers.litellm_provider import _default_completion_fn
from app.providers.registry import invalidate_tenant_provider_cache
from app.providers.workspace_turn_cancellation import current_turn_cancel_check
from app.repositories.runtime import session_repository
from litellm_stream_helpers import FakeStream, chunks_for
from workspace_turn_helpers import _post_message, _session


@pytest.mark.parametrize("fault", ["database", "pool"])
def test_stream_poll_database_failure_retries_and_turn_completes(client, candidate_headers, monkeypatch, caplog, fault):
    session_id = _session()
    message_id = _post_message(client, candidate_headers, session_id, "Check the current work.")
    inside_poll = ContextVar("test_inside_stop_poll", default=False)
    poll_attempts, injected = [], []
    read_state = session_repository.assistant_turn_stop_state

    def observed_read(*args, **kwargs):
        if current_turn_cancel_check.get() is None:
            return read_state(*args, **kwargs)
        poll_attempts.append(True)
        token = inside_poll.set(True)
        try:
            return read_state(*args, **kwargs)
        finally:
            inside_poll.reset(token)

    def fail_query(conn, cursor, statement, parameters, context, executemany):
        if inside_poll.get() and not injected and fault == "database":
            injected.append(True)
            return "SELECT 1 / 0", {}
        return statement, parameters

    def fail_checkout(*_args):
        if inside_poll.get() and not injected and fault == "pool":
            injected.append(True)
            raise PoolTimeoutError("PRIVATE_POOL_FAILURE")

    async def completion(**_kwargs):
        await asyncio.sleep(0.65)
        return FakeStream(chunks_for({"choices": [{"message": {"content": "Checked."}}]}))

    monkeypatch.setattr(session_repository, "assistant_turn_stop_state", observed_read)
    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", _default_completion_fn)
    monkeypatch.setattr("litellm.acompletion", completion)
    invalidate_tenant_provider_cache("tenant_a")
    event.listen(engine, "before_cursor_execute", fail_query, retval=True)
    event.listen(engine.pool, "checkout", fail_checkout)
    try:
        response = client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
                               json={"request_message_id": message_id})
    finally:
        event.remove(engine, "before_cursor_execute", fail_query)
        event.remove(engine.pool, "checkout", fail_checkout)
    assert injected == [True]
    assert response.status_code == 201, response.text
    assert response.json()["kind"] == "assistant_message"
    assert len(poll_attempts) >= 2
    assert "workspace_turn_stop_poll_failed" in caplog.text
    assert "PRIVATE_POOL_FAILURE" not in caplog.text
