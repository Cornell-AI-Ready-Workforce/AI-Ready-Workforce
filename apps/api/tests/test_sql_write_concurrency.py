"""Exercise PostgreSQL writes through shared repository instances."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from threading import Barrier, Event
from uuid import uuid4

import pytest
from sqlalchemy import event
from sqlalchemy.orm import sessionmaker

from app.db.session import engine
from app.events import build_stream_events
from app.repositories.sql_store import SQLStore
from app.repositories.sql_store_domains.workspace_errors import CandidateWorkspaceContextError
from app.services.audit_integrity import verify_audit_chain
from helpers import create_frozen_session


_TENANT = "tenant_a"
_THREADS = 8
_TIMEOUT = 10


@pytest.fixture
def repository(client):
    factory = sessionmaker(bind=engine, autoflush=False)
    return SQLStore(session_factory=factory), factory


def _session():
    return str(create_frozen_session(tenant_id=_TENANT, status="active").id)


def _run_concurrently(work, *, workers=_THREADS):
    barrier = Barrier(workers)

    def start(index):
        barrier.wait(timeout=_TIMEOUT)
        return work(index)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = [pool.submit(start, index) for index in range(workers)]
        return [future.result(timeout=_TIMEOUT * 2) for future in pending]


@contextmanager
def _overlap_inserts(table):
    barrier = Barrier(2)

    def before_execute(conn, cursor, statement, parameters, context, executemany):
        # Both writers have decided to insert before either can send the SQL.
        if statement.startswith(f"INSERT INTO {table} "):
            barrier.wait(timeout=_TIMEOUT)

    event.listen(engine, "before_cursor_execute", before_execute)
    try:
        yield
    finally:
        event.remove(engine, "before_cursor_execute", before_execute)


def _stream_event(key):
    return build_stream_events(
        [{"event_type": "notice_acknowledged", "payload": {"key": key}, "producer_event_id": key}],
        producer="session_ingest",
    )


def _assert_contiguous_stream(entries):
    assert [entry["stream_position"] for entry in entries] == list(range(1, len(entries) + 1))
    assert len({entry["producer_event_id"] for entry in entries}) == len(entries)


def test_concurrent_event_appends_keep_each_session_contiguous_and_replay_the_first_event(repository):
    store, _ = repository
    sessions = [_session(), _session()]
    first_events = {}
    for session_id in sessions:
        assert store.session_events.append_batch(session_id, _stream_event("replay")) == 1
        first_events[session_id] = store.session_events.get(session_id)[0]

    def append(index):
        session_id = sessions[index % len(sessions)]
        assert store.session_events.append_batch(session_id, _stream_event("replay")) == 0
        for batch in range(3):
            assert store.session_events.append_batch(session_id, _stream_event(f"{index}-{batch}")) == 1

    _run_concurrently(append)

    for session_id in sessions:
        entries = store.session_events.get(session_id)
        assert len(entries) == 1 + (_THREADS // len(sessions)) * 3
        _assert_contiguous_stream(entries)
        assert entries[0] == first_events[session_id]


@pytest.mark.parametrize("tenant_count", [1, 2])
def test_concurrent_audit_appends_pass_chain_verification(repository, tenant_count):
    store, _ = repository
    tenants = [f"audit-tenant-{index}" for index in range(tenant_count)]
    stamp = datetime.now(timezone.utc)

    def append(index):
        for entry in range(3):
            store.audit_logs.append({
                "tenant_id": tenants[index % tenant_count],
                "actor_role": "candidate",
                "action": "concurrency_test",
                "resource_type": "test_entry",
                "resource_id": f"{index}-{entry}",
                "created_at": stamp,
            })

    _run_concurrently(append)

    for tenant in tenants:
        entries = store.audit_logs.values_where(tenant_id=tenant)
        verified = verify_audit_chain(entries)
        assert verified.valid, verified
        assert verified.checked_entries == (_THREADS // tenant_count) * 3
        stamps = [datetime.fromisoformat(entry["created_at"]) for entry in entries]
        assert stamps == sorted(set(stamps))


def _append_message(store, session_id, message_id):
    return store.append_candidate_workspace_message(
        session_id=session_id,
        message_id=message_id,
        role="candidate",
        body="Test message",
        metadata={},
        created_by_actor="candidate",
        created_at=datetime.now(timezone.utc),
    )


def test_concurrent_workspace_messages_have_contiguous_sequences_and_one_event_per_id(repository):
    store, _ = repository
    session_id = _session()
    ids = [str(uuid4()) for _ in range(_THREADS // 2)]

    rows = _run_concurrently(lambda index: _append_message(store, session_id, ids[index // 2]))

    assert rows[::2] == rows[1::2]
    entries = store.session_events.get(session_id)
    assert len(entries) == len(ids)
    _assert_contiguous_stream(entries)
    assert [entry["event_type"] for entry in entries] == ["workspace_message_appended"] * len(ids)
    assert [entry["payload"]["seq"] for entry in entries] == list(range(1, len(ids) + 1))
    assert {entry["payload"]["message_id"] for entry in entries} == set(ids)
    for row in rows[::2]:
        assert store.candidate_workspace_messages[row["message_id"]]["seq"] == row["seq"]


def _create_context(store, session_id, context_item_id, *, max_pending=3):
    return store.create_candidate_workspace_context_item(
        tenant_id=_TENANT,
        session_id=session_id,
        context_item_id=context_item_id,
        created_by_subject="candidate",
        source_kind="artifact_revision",
        source_id="source",
        source_revision_id="revision",
        source_content_hash="a" * 64,
        segments=[],
        max_pending=max_pending,
    )


def test_concurrent_context_writes_enforce_pending_limit_and_replay_creation_and_removal(repository):
    store, _ = repository
    session_id = _session()
    shared = str(uuid4())

    results = _run_concurrently(lambda _: _create_context(store, session_id, shared))

    assert sum(created for _, created in results) == 1
    assert all(row == results[0][0] for row, _ in results)

    def add_another(_):
        try:
            return _create_context(store, session_id, str(uuid4()))
        except CandidateWorkspaceContextError as exc:
            assert str(exc) == "candidate_workspace_context_limit_reached"
            return None

    created = _run_concurrently(add_another)
    pending = store.list_candidate_workspace_context_items(
        tenant_id=_TENANT, session_id=session_id, created_by_subject="candidate", pending_only=True,
    )
    assert len(pending) == 3
    assert {row["context_item_id"] for row in pending} == {
        shared, *(result[0]["context_item_id"] for result in created if result is not None),
    }

    removed = _run_concurrently(lambda _: store.remove_candidate_workspace_context_item(
        tenant_id=_TENANT, session_id=session_id, context_item_id=shared, created_by_subject="candidate",
    ))
    assert sum(changed for _, changed in removed) == 1
    assert removed[0][0]["removed_at"] is not None
    assert all(row == removed[0][0] for row, _ in removed)


def test_context_id_collision_across_sessions_returns_the_domain_conflict(repository):
    store, factory = repository
    sessions = [_session(), _session()]
    stores = [store, SQLStore(session_factory=factory)]
    context_id = str(uuid4())

    def create(index):
        try:
            row, created = _create_context(stores[index], sessions[index], context_id)
        except CandidateWorkspaceContextError as exc:
            assert str(exc) == "candidate_workspace_context_id_conflict"
            return None
        assert created
        return row["session_id"]

    with _overlap_inserts("candidate_workspace_context_items"):
        results = _run_concurrently(create, workers=2)

    assert results.count(None) == 1
    assert next(result for result in results if result is not None) in sessions


def _invocation(session_id, tool_name, index):
    return {
        "invocation_id": str(uuid4()),
        "tenant_id": _TENANT,
        "session_id": session_id,
        "assistant_turn_id": str(uuid4()),
        "request_message_id": str(uuid4()),
        "step_index": index,
        "provider_tool_call_id": f"call-{index}",
        "tool_name": tool_name,
        "arguments": {},
    }


def test_concurrent_tool_receipts_have_one_request_and_one_completion_in_order(repository):
    store, _ = repository
    session_id = _session()
    invocations = [_invocation(session_id, "read", index) for index in range(_THREADS // 2)]

    def request_and_complete(index):
        invocation = invocations[index // 2]
        store.request_candidate_workspace_tool_invocation(invocation_row=invocation)
        return store.finish_candidate_workspace_tool_invocation(
            invocation_id=invocation["invocation_id"], status="completed", result={"ok": True},
        )

    receipts = _run_concurrently(request_and_complete)

    assert receipts[::2] == receipts[1::2]
    entries = store.session_events.get(session_id)
    assert len(entries) == 2 * len(invocations)
    _assert_contiguous_stream(entries)
    for receipt in receipts[::2]:
        invocation_id = receipt["invocation_id"]
        assert store.candidate_workspace_tool_invocations[invocation_id]["status"] == "completed"
        assert [
            entry["event_type"] for entry in entries
            if entry["payload"]["assistant_tool_invocation_id"] == invocation_id
        ] == ["assistant_workspace_tool_requested", "assistant_workspace_tool_completed"]


def test_concurrent_changesets_apply_one_revision_per_invocation_and_order_the_evidence(repository):
    store, _ = repository
    session_id = _session()
    invocations = [_invocation(session_id, "write", index) for index in range(_THREADS // 2)]
    changeset_ids = [str(uuid4()) for _ in invocations]
    for invocation in invocations:
        store.request_candidate_workspace_tool_invocation(invocation_row=invocation)

    def apply(index):
        step = index // 2
        return store.complete_candidate_workspace_changeset_tool_invocation(
            invocation_row=invocations[step],
            changeset_id=changeset_ids[step],
            summary="Create a report",
            rationale="Test change",
            operations=[{
                "operation_type": "create_artifact",
                "operation_payload": {
                    "artifact_type": "report",
                    "title": f"Report {step}",
                    "content": "Test content",
                    "metadata": {"path": f"report-{step}.md"},
                },
            }],
            supersede_pending=False,
            instruction_length=0,
            compiled_sha256="a" * 64,
        )

    receipts = _run_concurrently(apply)

    assert receipts[::2] == receipts[1::2]
    entries = store.session_events.get(session_id)
    _assert_contiguous_stream(entries)
    applied = [entry for entry in entries if entry["event_type"] == "changeset_applied"]
    assert len(applied) == len(changeset_ids)
    assert {entry["payload"]["changeset_id"] for entry in applied} == set(changeset_ids)
    for receipt, changeset_id in zip(receipts[::2], changeset_ids, strict=True):
        assert receipt["result"]["changeset_id"] == changeset_id
        assert store.candidate_workspace_change_sets[changeset_id]["status"] == "applied"
        turn_id = receipt["assistant_turn_id"]
        completed, = [
            entry for entry in entries if entry["event_type"] == "assistant_workspace_tool_completed"
            and entry["payload"]["assistant_turn_id"] == turn_id
        ]
        applied_event, = [entry for entry in applied if entry["payload"]["changeset_id"] == changeset_id]
        assert completed["stream_position"] < applied_event["stream_position"]
        revision, = applied_event["payload"]["revisions"]
        assert store.candidate_workspace_artifact_revisions[revision["revision_id"]][
            "created_from_changeset_id"
        ] == changeset_id


@pytest.mark.parametrize("write_kind", ["event", "message"])
def test_other_session_write_commits_while_first_transaction_is_open(repository, write_kind):
    store, factory = repository
    first_session, second_session = _session(), _session()
    held, release, completed = Event(), Event(), Event()

    def write(session_id):
        key = str(uuid4())
        if write_kind == "event":
            return store.session_events.append_batch(session_id, _stream_event(key))
        return _append_message(store, session_id, key)

    def hold_first_commit(db):
        if held.is_set():
            return
        held.set()
        if not release.wait(timeout=_TIMEOUT * 2):
            raise TimeoutError("test failed to release the first write")

    def write_second():
        try:
            return write(second_session)
        finally:
            completed.set()

    event.listen(factory, "before_commit", hold_first_commit)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(write, first_session)
            try:
                assert held.wait(timeout=_TIMEOUT), "first write did not reach commit"
                second = pool.submit(write_second)
                assert completed.wait(timeout=_TIMEOUT), "second session waited for the first to commit"
                second.result()
                assert len(store.session_events.get(second_session)) == 1
                assert not store.session_events.get(first_session)
            finally:
                release.set()
            first.result(timeout=_TIMEOUT)
    finally:
        event.remove(factory, "before_commit", hold_first_commit)


def test_concurrent_cache_puts_for_a_new_key_both_complete_and_keep_one_value(repository):
    store, _ = repository

    def put(index):
        store.put_idempotent("test-scope", "same-key", {"index": index})

    with _overlap_inserts("idempotency_cache"):
        _run_concurrently(put, workers=2)

    assert store.get_idempotent("test-scope", "same-key") in ({"index": 0}, {"index": 1})
    store.put_idempotent("test-scope", "same-key", {"index": 2})
    assert store.get_idempotent("test-scope", "same-key") == {"index": 2}
