from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import CheckConstraint, Text, UniqueConstraint, create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models.workspace import CandidateWorkspaceToolInvocationModel
from app.models.tenancy_classification import MODEL_TENANCY, TenancyKind
from app.repositories.sql_store import SQLStore
from app.services import assistant_file_reads
from app.services.ai_assistant_tools import ai_assistant_host


def _unique_column_sets(model: type) -> set[tuple[str, ...]]:
    return {
        tuple(column.name for column in constraint.columns)
        for constraint in model.__table__.constraints
        if isinstance(constraint, UniqueConstraint)
    }


def _foreign_key_shapes(
    model: type,
) -> set[tuple[tuple[str, ...], str, tuple[str, ...]]]:
    return {
        (
            tuple(column.name for column in constraint.columns),
            constraint.referred_table.name,
            tuple(element.column.name for element in constraint.elements),
        )
        for constraint in model.__table__.foreign_key_constraints
    }


@pytest.fixture
def _store():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        future=True,
        poolclass=StaticPool,
    )
    try:
        Base.metadata.create_all(engine)
        factory = sessionmaker(bind=engine, future=True)
        yield (
            SQLStore(
                session_factory=factory,
                tenant_session_factory=factory,
            ),
            factory,
        )
    finally:
        engine.dispose()


def test_tool_invocation_model_is_tenant_owned_and_state_constrained() -> None:
    model = CandidateWorkspaceToolInvocationModel

    assert model.__tablename__ == "candidate_workspace_tool_invocations"
    assert MODEL_TENANCY[model.__name__] is TenancyKind.TENANT_OWNED
    assert set(model.__table__.columns.keys()) == {
        "invocation_id",
        "tenant_id",
        "session_id",
        "assistant_turn_id",
        "request_message_id",
        "step_index",
        "provider_tool_call_id",
        "tool_name",
        "arguments",
        "status",
        "result",
        "result_sha256",
        "error_code",
        "created_at",
        "updated_at",
        "completed_at",
    }
    unique_sets = _unique_column_sets(model)
    assert ("tenant_id", "assistant_turn_id", "step_index") in unique_sets
    # No unique constraint over provider_tool_call_id: unbounded Gemini ids
    # exceed the btree index-row cap (ws19-rebench-r5 hit ProgramLimitExceeded
    # at 2768 bytes). Identity is the deterministic uuid5 invocation_id plus
    # the turn/step constraint; provider-call dedupe is enforced in the
    # assistant-turn service.
    assert (
        "tenant_id",
        "assistant_turn_id",
        "provider_tool_call_id",
    ) not in unique_sets
    assert {
        (
            ("tenant_id", "session_id"),
            "sessions",
            ("tenant_id", "id"),
        ),
    }.issubset(_foreign_key_shapes(model))
    assert all(
        target != "candidate_workspace_messages"
        for _, target, _ in _foreign_key_shapes(model)
    )

    checks = {
        constraint.name: str(constraint.sqltext)
        for constraint in model.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }
    assert set(checks) == {
        "ck_workspace_tool_invocations_status",
        "ck_workspace_tool_invocations_state",
        "ck_workspace_tool_invocations_step_index",
    }
    for status in ("requested", "completed", "failed"):
        assert f"'{status}'" in checks["ck_workspace_tool_invocations_status"]
        assert f"status = '{status}'" in checks["ck_workspace_tool_invocations_state"]
    assert "step_index >= 0" in checks["ck_workspace_tool_invocations_step_index"]


def test_sql_store_replays_requested_completed_and_failed_tool_steps(_store) -> None:
    store, factory = _store
    requested_at = datetime(2026, 7, 29, 20, 0, tzinfo=timezone.utc)
    requested_id = "697889d9-7895-54f7-adb8-cbb13f07a3aa"
    requested = {
        "invocation_id": requested_id,
        "tenant_id": "tenant-a",
        "session_id": "session-a",
        "assistant_turn_id": "turn-a",
        "request_message_id": "message-a",
        "step_index": 0,
        "provider_tool_call_id": "call-read-1",
        "tool_name": "read",
        "arguments": {"artifact_id": "artifact-a"},
        "status": "requested",
        "created_at": requested_at,
        "updated_at": requested_at,
    }
    store.candidate_workspace_tool_invocations[requested_id] = requested

    reloaded_store = SQLStore(
        session_factory=factory,
        tenant_session_factory=factory,
    )
    reloaded_requested = reloaded_store.candidate_workspace_tool_invocations[
        requested_id
    ]
    assert reloaded_requested["status"] == "requested"
    assert reloaded_requested["arguments"] == {"artifact_id": "artifact-a"}
    assert reloaded_requested["result"] is None

    completed_at = datetime(2026, 7, 29, 20, 0, 1, tzinfo=timezone.utc)
    reloaded_store.candidate_workspace_tool_invocations[requested_id] = {
        **reloaded_requested,
        "status": "completed",
        "result": {"content": "Kickoff date: August 12."},
        "result_sha256": "a" * 64,
        "updated_at": completed_at,
        "completed_at": completed_at,
    }

    failed_id = "1142f5c4-f40b-58cc-95e4-a2c752f671e6"
    reloaded_store.candidate_workspace_tool_invocations[failed_id] = {
        **requested,
        "invocation_id": failed_id,
        "assistant_turn_id": "turn-b",
        "provider_tool_call_id": "call-grep-1",
        "tool_name": "grep",
        "status": "failed",
        "error_code": "assistant_workspace_tool_failed",
        "updated_at": completed_at,
        "completed_at": completed_at,
    }

    final_store = SQLStore(
        session_factory=factory,
        tenant_session_factory=factory,
    )
    completed = final_store.candidate_workspace_tool_invocations[requested_id]
    failed = final_store.candidate_workspace_tool_invocations[failed_id]
    assert completed["status"] == "completed"
    assert completed["result"] == {"content": "Kickoff date: August 12."}
    assert completed["result_sha256"] == "a" * 64
    assert completed["error_code"] is None
    assert failed["status"] == "failed"
    assert failed["result"] is None
    assert failed["result_sha256"] is None
    assert failed["error_code"] == "assistant_workspace_tool_failed"


def test_provider_tool_call_id_is_unbounded_text() -> None:
    """Gemini 3.7 Flash tool-call ids embed a base64 thought-signature blob
    (call_N__thought__<blob>) that blows past any varchar cap; the previous
    255-char cap 503'd live assistant turns mid-attempt (ws19-rebench-r3).
    Provider ids are opaque correlation keys — store them unbounded."""
    column = CandidateWorkspaceToolInvocationModel.__table__.columns[
        "provider_tool_call_id"
    ]
    assert isinstance(column.type, Text)


@pytest.mark.parametrize("prior_read", [None, "default", "short_head", "whole_page", "tail"])
def test_written_revision_carries_the_default_read_unless_a_prior_read_covers_it(
    _store, monkeypatch, prior_read,
):
    store, _ = _store
    monkeypatch.setattr(assistant_file_reads, "store", store)
    artifact = {
        "artifact_id": "artifact-a",
        "artifact_type": "report",
        "title": "Plan",
        "status": "active",
        "latest_revision_id": "revision-a",
        "latest_revision": {
            "content": "Stored plan 🙂\n" * (20 if prior_read == "whole_page" else 4_000),
            "created_by_actor": "assistant",
            "created_from_changeset_id": "change-a",
            "metadata": {"path": "outputs/plan.md"},
        },
    }
    monkeypatch.setattr(ai_assistant_host, "_visible_artifacts", lambda _: [artifact])
    monkeypatch.setattr(ai_assistant_host, "_record_context_read", lambda *args, **kwargs: None)
    selector = {"artifact_id": artifact["artifact_id"]}
    expected = ai_assistant_host._read("session-a", selector, frozenset())
    if prior_read != "whole_page":
        assert expected["truncated"] is True
    now = datetime.now(timezone.utc)
    receipt = {
        "invocation_id": "invocation-read",
        "tenant_id": "tenant-a",
        "session_id": "session-a",
        "assistant_turn_id": "turn-b",
        "request_message_id": "message-b",
        "step_index": 0,
        "provider_tool_call_id": "call-read",
        "tool_name": "read",
        "status": "completed",
        "result_sha256": "a" * 64,
        "created_at": now,
        "updated_at": now,
        "completed_at": now,
    }
    expected_reads = [expected]
    if prior_read is not None:
        window = {}
        if prior_read == "short_head":
            window = {"length": 100}
        elif prior_read == "whole_page":
            window = {"length": 1_000}
        elif prior_read == "tail":
            window = {"offset": expected["truncation"]["content_bytes_returned"]}
        page = ai_assistant_host._read("session-a", {**selector, **window}, frozenset())
        store.candidate_workspace_tool_invocations["invocation-read"] = {
            **receipt,
            "arguments": {**selector, **window},
            "result": page,
        }
        if prior_read == "tail":
            expected_reads.append(page)
        elif prior_read == "whole_page":
            expected_reads = [page]

    assert assistant_file_reads.list_prior_read_results(
        tenant_id="tenant-a",
        session_id="session-a",
        exclude_assistant_turn_id="turn-c",
        visible_artifacts=[artifact],
    ) == expected_reads
