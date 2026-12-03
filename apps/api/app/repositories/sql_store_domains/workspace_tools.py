from __future__ import annotations

import json
from collections.abc import Iterable
from copy import deepcopy
from typing import Any, Callable
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.engine import Row

from app.events.envelope import EventStreamConflict, StreamEvent
from app.events.registry import build_stream_events
from app.models.workspace import (
    CandidateWorkspaceToolInvocationModel,
)
from app.models.events import (
    EventLogModel,
)
from app.models.sessions import (
    SessionModel,
)
from app.content.candidate_workspace_identity import (
    tool_result_sha256,
)
from app.repositories.sql_store_domains.values import _now
from app.repositories.sql_store_domains.workspace_errors import CandidateWorkspaceToolEffectError


class SQLWorkspaceToolsMixin:
    @staticmethod
    def _candidate_workspace_invocation_identity_matches(
        invocation: CandidateWorkspaceToolInvocationModel,
        expected: dict[str, Any],
    ) -> bool:
        return all(
            getattr(invocation, field) == expected.get(field)
            for field in (
                "invocation_id",
                "tenant_id",
                "session_id",
                "assistant_turn_id",
                "request_message_id",
                "step_index",
                "provider_tool_call_id",
                "tool_name",
                "arguments",
            )
        )

    @staticmethod
    def _candidate_workspace_invocation_event(
        invocation: CandidateWorkspaceToolInvocationModel,
        status: str,
    ) -> StreamEvent:
        payload = {
            "actor_type": "assistant",
            "assistant_turn_id": invocation.assistant_turn_id,
            "request_message_id": invocation.request_message_id,
            "assistant_tool_invocation_id": invocation.invocation_id,
            "provider_tool_call_id": invocation.provider_tool_call_id,
            "step_index": invocation.step_index,
            "tool_name": invocation.tool_name,
        }
        if status == "completed":
            payload["result_bytes"] = len(json.dumps(
                invocation.result, ensure_ascii=False, sort_keys=True, default=str,
            ).encode("utf-8"))
            payload["result_sha256"] = invocation.result_sha256
        elif status == "failed":
            payload["error_code"] = invocation.error_code
        return build_stream_events([{
            "event_type": f"assistant_workspace_tool_{status}",
            "payload": payload,
            "producer_event_id": f"assistant-turn-tool-{status}:{invocation.assistant_turn_id}:{invocation.step_index}",
        }], producer="assistant")[0]

    def request_candidate_workspace_tool_invocation(
        self, *, invocation_row: dict[str, Any],
        guard: Callable[[list[dict[str, Any]]], None] | None = None,
    ) -> dict[str, Any]:
        """Commit a requested receipt and its event under the session lock."""
        with self._tenant_session_factory() as db:
            tenant_id = db.execute(
                select(SessionModel.tenant_id)
                .where(SessionModel.id == invocation_row["session_id"])
                .with_for_update()
            ).scalar_one_or_none()
            if tenant_id is None or tenant_id != invocation_row["tenant_id"]:
                raise CandidateWorkspaceToolEffectError("assistant_turn_state_malformed")
            if guard is not None:
                guard([
                    self.session_events._serialize(row)
                    for row in db.execute(
                        select(EventLogModel).where(
                            EventLogModel.session_id == invocation_row["session_id"],
                            EventLogModel.tenant_id == tenant_id,
                        ).order_by(EventLogModel.stream_position.asc())
                    ).scalars().all()
                ])
            invocation = db.execute(
                select(CandidateWorkspaceToolInvocationModel).where(
                    CandidateWorkspaceToolInvocationModel.invocation_id == invocation_row["invocation_id"],
                )
            ).scalar_one_or_none()
            if invocation is not None:
                if not self._candidate_workspace_invocation_identity_matches(invocation, invocation_row):
                    raise CandidateWorkspaceToolEffectError("assistant_turn_state_malformed")
                return self.candidate_workspace_tool_invocations._serialize_row(invocation)
            invocation = CandidateWorkspaceToolInvocationModel(**invocation_row)
            db.add(invocation)
            db.flush()
            self._append_candidate_workspace_tool_events(
                db, tenant_id=tenant_id, session_id=invocation.session_id,
                events=[self._candidate_workspace_invocation_event(invocation, "requested")],
            )
            db.commit()
            return self.candidate_workspace_tool_invocations._serialize_row(invocation)

    @staticmethod
    def _lock_candidate_workspace_tool_invocation(
        db: Any, invocation_id: str,
    ) -> tuple[Row[Any], CandidateWorkspaceToolInvocationModel]:
        # Resolve the owner through RLS, then lock session before invocation,
        # matching failed-turn close-out and event appends across API processes.
        session = db.execute(
            select(SessionModel.id, SessionModel.tenant_id, SessionModel.status, SessionModel.policy).where(
                SessionModel.id == select(CandidateWorkspaceToolInvocationModel.session_id)
                .where(CandidateWorkspaceToolInvocationModel.invocation_id == invocation_id)
                .scalar_subquery(),
            ).with_for_update()
        ).one_or_none()
        if session is None:
            raise CandidateWorkspaceToolEffectError("assistant_turn_state_malformed")
        invocation = db.execute(
            select(CandidateWorkspaceToolInvocationModel).where(
                CandidateWorkspaceToolInvocationModel.invocation_id == invocation_id,
                CandidateWorkspaceToolInvocationModel.session_id == session.id,
                CandidateWorkspaceToolInvocationModel.tenant_id == session.tenant_id,
            ).with_for_update()
        ).scalar_one_or_none()
        if invocation is None:
            raise CandidateWorkspaceToolEffectError("assistant_turn_state_malformed")
        return session, invocation

    def finish_candidate_workspace_tool_invocation(
        self, *, invocation_id: str, status: str, result: Any = None,
        error_code: str | None = None, preceding_events: Iterable[StreamEvent] = (),
    ) -> dict[str, Any]:
        """Commit a completion or failure receipt and all its evidence together."""
        result_hash = tool_result_sha256(result) if status == "completed" else None
        with self._tenant_session_factory() as db:
            session, invocation = self._lock_candidate_workspace_tool_invocation(db, invocation_id)
            tenant_id = session.tenant_id
            if invocation.status == status:
                if (invocation.result != result or invocation.result_sha256 != result_hash
                        or invocation.error_code != error_code):
                    raise CandidateWorkspaceToolEffectError("assistant_turn_state_malformed")
                return self.candidate_workspace_tool_invocations._serialize_row(invocation)
            if invocation.status != "requested":
                raise CandidateWorkspaceToolEffectError("assistant_turn_state_malformed")
            now = _now()
            invocation.status = status
            invocation.result = result
            invocation.result_sha256 = result_hash
            invocation.error_code = error_code
            invocation.updated_at = now
            invocation.completed_at = now
            db.flush()
            self._append_candidate_workspace_tool_events(
                db, tenant_id=tenant_id, session_id=invocation.session_id,
                events=[*preceding_events, self._candidate_workspace_invocation_event(invocation, status)],
            )
            db.commit()
            return self.candidate_workspace_tool_invocations._serialize_row(invocation)

    @staticmethod
    def _append_candidate_workspace_tool_events(
        db: Any,
        *,
        tenant_id: str,
        session_id: str,
        events: Iterable[StreamEvent],
    ) -> None:
        next_position = (
            int(
                db.execute(
                    select(func.max(EventLogModel.stream_position)).where(
                        EventLogModel.tenant_id == tenant_id,
                        EventLogModel.session_id == session_id,
                    )
                ).scalar()
                or 0
            )
            + 1
        )
        events = list(events)
        if not events:
            return
        records = db.scalars(select(EventLogModel).where(
            EventLogModel.tenant_id == tenant_id, EventLogModel.session_id == session_id,
            EventLogModel.producer_event_id.in_([e.producer_event_id for e in events]),
        ))
        by_producer = {row.producer_event_id: row for row in records}
        for event in events:
            existing = by_producer.get(event.producer_event_id)
            if existing is not None:
                if (
                    existing.event_type == event.event_type
                    and existing.payload == event.payload
                ):
                    continue
                raise EventStreamConflict(
                    event.producer_event_id, session_id=session_id
                )
            row = EventLogModel(
                id=str(uuid4()),
                tenant_id=tenant_id,
                session_id=session_id,
                event_type=event.event_type,
                payload=deepcopy(event.payload),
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
            db.add(row)
            by_producer[event.producer_event_id] = row
            next_position += 1

    def fail_candidate_workspace_changeset_tool_invocation(
        self,
        *,
        invocation_row: dict[str, Any],
        error_code: str,
        instruction_length: int,
        turn_persona_payload: dict[str, Any],
        guard: Callable[[list[dict[str, Any]]], None] | None = None,
    ) -> dict[str, Any]:
        """Fail a mutation receipt and persist its full evidence chain atomically.

        ``guard`` runs under the session row lock before any write; raising from
        it (a cancel marker already committed) rolls the whole batch back so the
        mutation-failure terminal never races a cancel into a double terminal.
        """
        invocation_id = str(invocation_row.get("invocation_id") or "")
        with self._tenant_session_factory() as db:
            _, invocation = self._lock_candidate_workspace_tool_invocation(db, invocation_id)
            if (
                invocation.tool_name not in {"edit", "patch", "write"}
                or not self._candidate_workspace_invocation_identity_matches(
                    invocation,
                    invocation_row,
                )
                or not isinstance(error_code, str)
                or not error_code
                or isinstance(instruction_length, bool)
                or not isinstance(instruction_length, int)
                or instruction_length < 0
            ):
                raise CandidateWorkspaceToolEffectError(
                    "assistant_turn_state_malformed"
                )
            tenant_id = invocation.tenant_id
            session_id = invocation.session_id
            if invocation.status == "failed":
                if invocation.error_code != error_code:
                    raise CandidateWorkspaceToolEffectError(
                        "assistant_turn_state_malformed"
                    )
            elif invocation.status == "requested":
                if guard is not None:
                    guard(
                        [
                            {
                                "event_type": event_row.event_type,
                                "payload": event_row.payload,
                            }
                            for event_row in db.execute(
                                select(EventLogModel)
                                .where(EventLogModel.session_id == session_id)
                                .order_by(EventLogModel.stream_position.asc())
                            )
                            .scalars()
                            .all()
                        ]
                    )
                now = _now()
                invocation.status = "failed"
                invocation.result = None
                invocation.result_sha256 = None
                invocation.error_code = error_code
                invocation.updated_at = now
                invocation.completed_at = now
            else:
                raise CandidateWorkspaceToolEffectError(
                    "assistant_turn_state_malformed"
                )

            common_payload = {
                "actor_type": "assistant",
                "assistant_turn_id": invocation.assistant_turn_id,
                "request_message_id": invocation.request_message_id,
                "assistant_tool_invocation_id": invocation.invocation_id,
                "provider_tool_call_id": invocation.provider_tool_call_id,
                "step_index": invocation.step_index,
                "tool_name": invocation.tool_name,
            }
            events = build_stream_events(
                [
                    {
                        "event_type": "assistant_changeset_prepare_requested",
                        "payload": {
                            **common_payload,
                            "instruction_length": instruction_length,
                        },
                        "producer_event_id": (
                            "assistant-turn-prepare-requested:"
                            f"{invocation.assistant_turn_id}"
                        ),
                    },
                    {
                        "event_type": "assistant_changeset_prepare_failed",
                        "payload": {
                            **common_payload,
                            "error_code": error_code,
                        },
                        "producer_event_id": (
                            "assistant-turn-prepare-failed:"
                            f"{invocation.assistant_turn_id}"
                        ),
                    },
                    {
                        "event_type": "assistant_workspace_tool_failed",
                        "payload": {
                            **common_payload,
                            "error_code": error_code,
                        },
                        "producer_event_id": (
                            "assistant-turn-tool-failed:"
                            f"{invocation.assistant_turn_id}:"
                            f"{invocation.step_index}"
                        ),
                    },
                    {
                        "event_type": "assistant_turn_failed",
                        "payload": {
                            **common_payload,
                            **turn_persona_payload,
                            "error_code": error_code,
                        },
                        "producer_event_id": (
                            "assistant-turn-terminal:"
                            f"{invocation.assistant_turn_id}"
                        ),
                    },
                ],
                producer="assistant_changeset",
            )
            self._append_candidate_workspace_tool_events(
                db,
                tenant_id=tenant_id,
                session_id=session_id,
                events=events,
            )
            db.commit()
            return self.candidate_workspace_tool_invocations._serialize_row(
                invocation
            )
