from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock
from uuid import UUID, uuid4

from sqlalchemy import event, func, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import sessionmaker

from helpers import create_frozen_session
from app.db.session import SessionLocal, engine
from app.events.registry import build_stream_events
from app.models.workspace import (
    CandidateWorkspaceChangeSetModel,
    CandidateWorkspaceMessageModel,
)
from app.models.events import (
    EventLogModel,
)
from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import session_repository
from app.projections import stream


def _completed_message_turn() -> tuple[str, str, str]:
    session = create_frozen_session(
        candidate_id="candidate_1",
        status="active",
        policy={"assistant_mode": "assessment_ai_assisted"},
    )
    session_id = str(session.id)
    request = workspace_service.append_message(
        session_id=session_id,
        role="candidate",
        body="Summarize the evidence.",
        created_by_actor="candidate",
    )
    turn_id = str(uuid4())
    session_repository.append_events(
        UUID(session_id),
        [
            {
                "event_type": "assistant_turn_started",
                "payload": {
                    "assistant_turn_id": turn_id,
                    "request_message_id": request["message_id"],
                    "candidate_id": "candidate_1",
                },
            }
        ],
        producer="assistant",
    )
    reply = workspace_service.append_message(
        session_id=session_id,
        role="assistant",
        body="The evidence supports the recommendation.",
        created_by_actor="assistant",
        metadata={
            "assistant_turn_id": turn_id,
            "request_message_id": request["message_id"],
        },
    )
    session_repository.append_events(
        UUID(session_id),
        [
            {
                "event_type": "assistant_turn_completed",
                "payload": {
                    "assistant_turn_id": turn_id,
                    "request_message_id": request["message_id"],
                    "outcome_kind": "assistant_message",
                    "assistant_message_id": reply["message_id"],
                },
            }
        ],
        producer="assistant",
    )
    return session_id, request["message_id"], reply["message_id"]


def _commit_change_set_turn(session_id: str) -> tuple[str, str]:
    now = datetime.now(timezone.utc)
    request_message_id = str(uuid4())
    changeset_id = str(uuid4())
    turn_id = str(uuid4())
    raw_events = [
        (
            "candidate_workspace",
            {
                "event_type": "workspace_message_appended",
                "payload": {
                    "message_id": request_message_id,
                    "role": "candidate",
                    "seq": 3,
                },
            },
        ),
        (
            "assistant",
            {
                "event_type": "assistant_turn_started",
                "payload": {
                    "assistant_turn_id": turn_id,
                    "request_message_id": request_message_id,
                    "candidate_id": "candidate_1",
                },
            },
        ),
        (
            "assistant_changeset",
            {
                "event_type": "assistant_changeset_prepare_requested",
                "payload": {
                    "assistant_turn_id": turn_id,
                    "request_message_id": request_message_id,
                },
            },
        ),
        (
            "assistant_changeset",
            {
                "event_type": "changeset_created",
                "payload": {"changeset_id": changeset_id},
            },
        ),
        (
            "assistant_changeset",
            {
                "event_type": "assistant_changeset_prepare_completed",
                "payload": {
                    "assistant_turn_id": turn_id,
                    "request_message_id": request_message_id,
                    "changeset_id": changeset_id,
                },
            },
        ),
        (
            "assistant",
            {
                "event_type": "assistant_turn_completed",
                "payload": {
                    "assistant_turn_id": turn_id,
                    "request_message_id": request_message_id,
                    "outcome_kind": "change_set",
                    "changeset_id": changeset_id,
                },
            },
        ),
    ]
    stream_events = [
        build_stream_events([raw_event], producer=producer)[0]
        for producer, raw_event in raw_events
    ]
    with SessionLocal() as db:
        next_position = int(
            db.execute(
                select(func.max(EventLogModel.stream_position)).where(
                    EventLogModel.session_id == session_id
                )
            ).scalar()
            or 0
        ) + 1
        db.add(
            CandidateWorkspaceMessageModel(
                message_id=request_message_id,
                tenant_id="tenant_a",
                session_id=session_id,
                role="candidate",
                body="Prepare a reviewable revision.",
                metadata_json={},
                seq=3,
                created_by_actor="candidate",
                created_at=now,
            )
        )
        db.add(
            CandidateWorkspaceChangeSetModel(
                changeset_id=changeset_id,
                tenant_id="tenant_a",
                session_id=session_id,
                status="pending",
                summary="Revise the recommendation",
                rationale="The candidate requested a reviewable change.",
                note=None,
                operations=[],
                created_by_actor="assistant",
                supersedes_changeset_id=None,
                apply_error_code=None,
                created_at=now,
                decided_at=None,
                applied_at=None,
            )
        )
        for offset, stream_event in enumerate(stream_events):
            db.add(
                EventLogModel(
                    id=str(uuid4()),
                    tenant_id="tenant_a",
                    session_id=session_id,
                    event_type=stream_event.event_type,
                    payload=stream_event.payload,
                    created_at=stream_event.occurred_at,
                    stream_position=next_position + offset,
                    occurred_at=stream_event.occurred_at,
                    schema_version=stream_event.schema_version,
                    event_schema_version=stream_event.event_schema_version,
                    actor=stream_event.actor.value,
                    producer=stream_event.producer,
                    trust_class=stream_event.trust_class.value,
                    producer_event_id=stream_event.producer_event_id,
                )
            )
        db.commit()
    return request_message_id, changeset_id


def _commit_message(session_id: str, *, seq: int) -> str:
    message_id = str(uuid4())
    with SessionLocal() as db:
        db.add(
            CandidateWorkspaceMessageModel(
                message_id=message_id,
                tenant_id="tenant_a",
                session_id=session_id,
                role="candidate",
                body="Committed after the projection snapshot began.",
                metadata_json={},
                seq=seq,
                created_by_actor="candidate",
                created_at=datetime.now(timezone.utc),
            )
        )
        db.commit()
    return message_id


def test_conversation_uses_one_snapshot_during_turn_finalization(client) -> None:
    session_id, first_request_id, first_reply_id = _completed_message_turn()
    committed: tuple[str, str] | None = None

    def commit_after_message_read(
        _conn, _cursor, statement, _parameters, _context, _executemany
    ) -> None:
        nonlocal committed
        if (
            committed is None
            and statement.lstrip().upper().startswith("SELECT")
            and "FROM candidate_workspace_messages" in statement
        ):
            committed = _commit_change_set_turn(session_id)

    event.listen(engine, "after_cursor_execute", commit_after_message_read)
    try:
        conversation = workspace_service.conversation_items(
            session_id,
            tenant_id="tenant_a",
        )
    finally:
        event.remove(engine, "after_cursor_execute", commit_after_message_read)

    assert committed is not None
    visible_message_ids = {
        item["message"]["message_id"]
        for item in conversation["items"]
        if item["kind"] == "message"
    }
    assert visible_message_ids == {first_request_id, first_reply_id}
    assert all(item["kind"] != "change_set" for item in conversation["items"])

    later = workspace_service.conversation_items(session_id, tenant_id="tenant_a")
    assert committed[0] in {
        item["message"]["message_id"]
        for item in later["items"]
        if item["kind"] == "message"
    }
    assert committed[1] in {
        item["changeset"]["changeset_id"]
        for item in later["items"]
        if item["kind"] == "change_set"
    }


def test_stream_slice_excludes_rows_committed_after_snapshot_start(client) -> None:
    from app.projections import load_stream_slice

    session_id, first_request_id, first_reply_id = _completed_message_turn()
    committed_message_id: str | None = None

    def commit_after_session_read(
        _conn, _cursor, statement, _parameters, _context, _executemany
    ) -> None:
        nonlocal committed_message_id
        if (
            committed_message_id is None
            and statement.lstrip().upper().startswith("SELECT")
            and "FROM sessions" in statement
        ):
            committed_message_id = _commit_message(session_id, seq=3)

    event.listen(engine, "after_cursor_execute", commit_after_session_read)
    try:
        stream = load_stream_slice(session_id, tenant_id="tenant_a")
    finally:
        event.remove(engine, "after_cursor_execute", commit_after_session_read)

    assert committed_message_id is not None
    assert {message["message_id"] for message in stream.messages} == {
        first_request_id,
        first_reply_id,
    }
    assert committed_message_id in {
        message["message_id"]
        for message in load_stream_slice(
            session_id,
            tenant_id="tenant_a",
        ).messages
    }


def test_stream_slice_queries_are_session_scoped_in_one_transaction(
    client,
    monkeypatch,
) -> None:
    from app.projections import load_stream_slice
    from app.projections import stream as stream_module

    session_id, _, _ = _completed_message_turn()
    direct_factory = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        future=True,
    )
    monkeypatch.setattr(
        stream_module,
        "get_session_for_tenant",
        lambda _tenant_id: direct_factory(),
    )
    statements: list[str] = []
    transaction_count = 0

    def capture_statement(
        _conn, _cursor, statement, _parameters, _context, _executemany
    ) -> None:
        statements.append(statement)

    def count_transaction(_conn) -> None:
        nonlocal transaction_count
        transaction_count += 1

    event.listen(engine, "before_cursor_execute", capture_statement)
    event.listen(engine, "begin", count_transaction)
    try:
        load_stream_slice(session_id, tenant_id="tenant_a")
    finally:
        event.remove(engine, "before_cursor_execute", capture_statement)
        event.remove(engine, "begin", count_transaction)

    assert transaction_count == 1
    for table_name in (
        "candidate_workspace_messages",
        "candidate_workspace_artifact_revisions",
        "candidate_workspace_change_sets",
        "llm_call_records",
    ):
        selects = [
            statement
            for statement in statements
            if statement.lstrip().upper().startswith("SELECT")
            and f"FROM {table_name}" in statement
        ]
        assert len(selects) == 1
        assert f"{table_name}.session_id" in selects[0]
        assert f"{table_name}.tenant_id" in selects[0]


def test_stream_selects_only_llm_projection_columns(monkeypatch):
    statements = []
    db = MagicMock()
    db.__enter__.return_value = db
    db.get_bind.return_value.dialect.name = "postgresql"

    def execute(statement):
        statements.append(str(statement.compile(dialect=postgresql.dialect())))
        result = MagicMock()
        result.scalar_one_or_none.return_value = "tenant_a"
        result.scalars.return_value.all.return_value = []
        result.mappings.return_value = []
        return result

    db.execute.side_effect = execute
    monkeypatch.setattr(stream, "get_session_for_tenant", lambda tenant_id: db)
    stream.load_stream_slice("session", tenant_id="tenant_a")
    sql, = [sql for sql in statements if "FROM llm_call_records" in sql]
    assert "llm_call_records.raw_response_body" not in sql
    assert "llm_call_records.request_params" not in sql
    for column in ("id", "tenant_id", "session_id", "created_at"):
        assert f"llm_call_records.{column}" in sql
