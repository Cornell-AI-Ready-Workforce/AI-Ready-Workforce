from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from typing import Any, Callable
from uuid import uuid4

from sqlalchemy import case, delete, func, or_, select
from sqlalchemy.engine import Row
from sqlalchemy.orm import sessionmaker

from app.events.envelope import EventStreamConflict, StreamEvent
from app.models.workspace import (
    CandidateWorkspaceToolInvocationModel,
)
from app.models.events import (
    EventLogModel,
)
from app.models.sessions import (
    SessionModel,
)
from app.repositories.session_writes import resume_reset_employee_on_start
from app.repositories.sql_store_domains.workspace_tools import SQLWorkspaceToolsMixin
from app.repositories.sql_store_domains.values import _now, _to_storage_key


class SQLEventMap:
    def __init__(self, *, session_factory: sessionmaker) -> None:
        self._session_factory = session_factory

    @staticmethod
    def _serialize(row: EventLogModel) -> dict[str, Any]:
        return {
            "id": row.id,
            "event_type": row.event_type,
            "payload": row.payload,
            "created_at": row.created_at.isoformat().replace("+00:00", "Z"),
            "stream_position": row.stream_position,
            "occurred_at": (
                row.occurred_at.isoformat().replace("+00:00", "Z")
                if row.occurred_at is not None
                else None
            ),
            "schema_version": row.schema_version,
            "event_schema_version": row.event_schema_version,
            "actor": row.actor,
            "producer": row.producer,
            "trust_class": row.trust_class,
            "producer_event_id": row.producer_event_id,
        }

    def _fetch(self, session_id: Any) -> list[dict[str, Any]]:
        key = _to_storage_key(session_id)
        with self._session_factory() as db:
            rows = (
                db.execute(
                    select(EventLogModel)
                    .where(EventLogModel.session_id == key)
                    .order_by(EventLogModel.stream_position.asc())
                )
                .scalars()
                .all()
            )
            return [self._serialize(row) for row in rows]

    def get(self, session_id: Any, default: Any | None = None) -> list[dict[str, Any]] | Any:
        items = self._fetch(session_id)
        if not items:
            return default if default is not None else []
        return items

    def count(self, session_id: Any) -> int:
        with self._session_factory() as db:
            return db.scalar(select(func.count()).select_from(EventLogModel).where(
                EventLogModel.session_id == _to_storage_key(session_id),
            ))

    def assistant_turn_stop_state(
        self, session_id: Any, *, turn_id: str, request_message_id: str,
    ) -> str | None:
        """Read stop markers in one statement through principal-scoped RLS.

        Keep duplicate/mismatched cancellation validation and the first recorded
        orphan/closed failure without transferring the session's event bodies.
        """
        model = EventLogModel
        scope = (
            model.session_id == _to_storage_key(session_id),
            model.payload["assistant_turn_id"].as_string() == turn_id,
        )
        cancelled = select(model.id).where(*scope, model.event_type == "assistant_turn_cancelled")
        malformed = or_(
            cancelled.offset(1).exists(),
            cancelled.where(model.payload["request_message_id"].as_string().is_distinct_from(request_message_id)).exists(),
        )
        failure = select(model.payload["error_code"].as_string()).where(
            *scope, model.event_type == "assistant_turn_failed",
            model.payload["error_code"].as_string().in_(
                ("assistant_turn_orphaned", "candidate_workspace_mutation_closed")
            ),
        ).order_by(model.stream_position).limit(1).scalar_subquery()
        with self._session_factory() as db:
            return db.scalar(select(case(
                (cancelled.exists(), case((malformed, "assistant_turn_state_malformed"), else_="cancelled")),
                else_=failure,
            )))

    def _lock_session(self, db: Any, session_key: str) -> Row[Any] | None:
        """Lock the owning session and return only the append guard columns.

        ``FOR UPDATE`` on the session row serializes concurrent appenders to the
        same session on Postgres, so ``MAX(stream_position)+1`` stays gap-free
        under contention.
        """
        return db.execute(
            select(SessionModel.tenant_id, SessionModel.status, SessionModel.policy)
            .where(SessionModel.id == session_key)
            .with_for_update()
        ).one_or_none()

    def _next_position(self, db: Any, session_key: str) -> int:
        current_max = db.execute(
            select(func.max(EventLogModel.stream_position)).where(
                EventLogModel.session_id == session_key
            )
        ).scalar()
        return int(current_max or 0) + 1

    def append_batch(
        self,
        session_id: Any,
        events: Iterable[StreamEvent],
        *,
        unique_event_types: frozenset[str] = frozenset(),
        guard: Callable[[list[dict[str, Any]]], None] | None = None,
        guard_event_types: tuple[str, ...] | None = None,
        session_guard: Callable[[Any, list[dict[str, Any]]], None] | None = None,
        on_insert: Callable[[Any], None] | None = None,
    ) -> int:
        """Append a batch of stream events in one transaction.

        Positions are contiguous per session (``MAX(stream_position)+1``,
        allocated under a ``FOR UPDATE`` lock of the session row); each event's
        ``producer_event_id`` gives idempotency (same key + same content is a
        no-op, same key + different content raises ``EventStreamConflict``).
        Returns the number of newly-inserted input events.

        ``guard``, when supplied, is called with the session's current events
        (serialized, ordered) while the session row lock is held and before any
        insert. Raising from it aborts the whole batch (transaction rolls back,
        nothing is appended) — this lets a caller re-check and veto a terminal
        write atomically against a concurrent appender under the same lock.
        ``guard_event_types`` limits that read to the types the guards use; without
        it the guards receive the whole stream.
        ``session_guard`` also receives the locked session for status/deadline
        checks in the append transaction.
        ``on_insert`` writes retained content in this transaction only when a new
        event was inserted; any failure rolls back both the event and content.
        """
        events = list(events)
        if not events:
            return 0
        with self._session_factory() as db:
            inserted = self.append_batch_in(
                db, session_id, events, unique_event_types=unique_event_types,
                guard=guard, guard_event_types=guard_event_types,
                session_guard=session_guard, on_insert=on_insert,
            )
            db.commit()
        return inserted

    def append_batch_in(
        self,
        db: Any,
        session_id: Any,
        events: Iterable[StreamEvent],
        *,
        unique_event_types: frozenset[str] = frozenset(),
        guard: Callable[[list[dict[str, Any]]], None] | None = None,
        guard_event_types: tuple[str, ...] | None = None,
        session_guard: Callable[[Any, list[dict[str, Any]]], None] | None = None,
        on_insert: Callable[[Any], None] | None = None,
    ) -> int:
        """append_batch in the caller's transaction, for a caller that writes more under the session row lock.

        The caller commits. The session row lock serializes this append with append_batch.
        """
        from app.core.candidate_session import CANDIDATE_MUTABLE_SESSION_STATUSES

        events = list(events)
        key = _to_storage_key(session_id)
        inserted = 0
        if events:
            session = self._lock_session(db, key)
            tenant_id = session.tenant_id if session is not None else None
            if guard is not None or session_guard is not None:
                stream = select(EventLogModel).where(EventLogModel.session_id == key)
                if guard_event_types is not None:
                    stream = stream.where(EventLogModel.event_type.in_(guard_event_types))
                current = [
                    self._serialize(row)
                    for row in db.scalars(stream.order_by(EventLogModel.stream_position.asc()))
                ]
                if session_guard is not None:
                    session_guard(session, current)
                if guard is not None:
                    guard(current)
            next_position = self._next_position(db, key)
            for event in events:
                if (
                    event.event_type == "assistant_turn_failed"
                    and event.payload.get("error_code") == "assistant_turn_orphaned"
                    and session is not None
                    and session.status not in CANDIDATE_MUTABLE_SESSION_STATUSES
                ):
                    event = replace(event, payload={
                        **event.payload, "error_code": "candidate_workspace_mutation_closed",
                    })
                existing = db.execute(
                    select(EventLogModel).where(
                        EventLogModel.session_id == key,
                        EventLogModel.producer_event_id == event.producer_event_id,
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    if (
                        existing.event_type == event.event_type
                        and existing.payload == event.payload
                    ):
                        continue
                    raise EventStreamConflict(event.producer_event_id, session_id=str(key))
                if event.event_type in unique_event_types:
                    duplicate_type = db.execute(
                        select(EventLogModel.id).where(
                            EventLogModel.session_id == key,
                            EventLogModel.event_type == event.event_type,
                        )
                    ).scalar_one_or_none()
                    if duplicate_type is not None:
                        continue
                if event.event_type == "session_started" and event.producer == "session_lifecycle":
                    resume_reset_employee_on_start(db, tenant_id, key, event.occurred_at)
                if event.event_type == "assistant_turn_failed":
                    invocations = db.execute(
                        select(CandidateWorkspaceToolInvocationModel).where(
                            CandidateWorkspaceToolInvocationModel.tenant_id == tenant_id,
                            CandidateWorkspaceToolInvocationModel.session_id == key,
                            CandidateWorkspaceToolInvocationModel.assistant_turn_id
                            == event.payload["assistant_turn_id"],
                            CandidateWorkspaceToolInvocationModel.status == "requested",
                        ).order_by(
                            CandidateWorkspaceToolInvocationModel.step_index,
                            CandidateWorkspaceToolInvocationModel.invocation_id,
                        ).with_for_update()
                    ).scalars().all()
                    if invocations:
                        now = _now()
                        for invocation in invocations:
                            invocation.status = "failed"
                            invocation.result = None
                            invocation.result_sha256 = None
                            invocation.error_code = event.payload["error_code"]
                            invocation.updated_at = now
                            invocation.completed_at = now
                        # Flush prior batch events before allocating the tool failures'
                        # positions. Receipts, tool failures, and terminal commit together.
                        db.flush()
                        SQLWorkspaceToolsMixin._append_candidate_workspace_tool_events(
                            db, tenant_id=tenant_id, session_id=key,
                            events=[SQLWorkspaceToolsMixin._candidate_workspace_invocation_event(invocation, "failed")
                                    for invocation in invocations],
                        )
                        db.flush()
                        next_position = self._next_position(db, key)
                db.add(
                    EventLogModel(
                        id=str(uuid4()),
                        tenant_id=tenant_id,
                        session_id=key,
                        event_type=event.event_type,
                        payload=event.payload,
                        created_at=event.occurred_at,
                        stream_position=next_position,
                        occurred_at=event.occurred_at,
                        schema_version=event.schema_version,
                        event_schema_version=event.event_schema_version,
                        actor=event.actor.value,
                        producer=event.producer,
                        trust_class=event.trust_class.value,
                        producer_event_id=event.producer_event_id,
                    )
                )
                next_position += 1
                inserted += 1
            if inserted and on_insert is not None:
                on_insert(db)
        return inserted

    def clear(self) -> None:
        with self._session_factory() as db:
            db.execute(delete(EventLogModel))
            db.commit()
