from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from typing import Any, Callable

from sqlalchemy import func, select

from app.events.registry import build_stream_events
from app.models.workspace import (
    CandidateWorkspaceContextItemModel,
    CandidateWorkspaceMessageModel,
)
from app.models.events import (
    EventLogModel,
)
from app.models.sessions import (
    SessionModel,
)
from app.repositories.sql_store_domains.values import _to_storage_key
from app.repositories.sql_store_domains.workspace_errors import (
    CandidateWorkspaceContextError,
    CandidateWorkspaceMessageConflictError,
)


class SQLWorkspaceMessagesMixin:
    def append_candidate_workspace_message(
        self,
        *,
        session_id: Any,
        message_id: str,
        role: str,
        body: str,
        metadata: dict[str, Any],
        created_by_actor: str,
        created_at: datetime,
        created_by_subject: str | None = None,
        context_item_ids: list[str] | None = None,
        question_message_id: str | None = None,
        event_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Append a message, its event, and consume selected context atomically."""
        session_key = _to_storage_key(session_id)
        ordered_context_ids = context_item_ids or []
        with self._tenant_session_factory() as db:
            tenant_id = db.execute(
                select(SessionModel.tenant_id)
                .where(SessionModel.id == session_key)
                .with_for_update()
            ).scalar_one_or_none()
            if tenant_id is None:
                raise RuntimeError("session_not_found")
            if created_by_actor == "candidate":
                from app.repositories.session_clock import PAUSED_DETAIL, timebox_paused
                from app.repositories.timebox_events import list_timebox_events

                if timebox_paused(list_timebox_events(session_key, db=db)):
                    raise CandidateWorkspaceMessageConflictError(PAUSED_DETAIL)
            existing = db.execute(
                select(CandidateWorkspaceMessageModel).where(
                    CandidateWorkspaceMessageModel.tenant_id == tenant_id,
                    CandidateWorkspaceMessageModel.session_id == session_key,
                    CandidateWorkspaceMessageModel.message_id == message_id,
                )
            ).scalar_one_or_none()
            if existing is not None:
                return self.candidate_workspace_messages._serialize_row(existing)
            context_rows: list[CandidateWorkspaceContextItemModel] = []
            if metadata.get("interaction_type") == "starting_suggestion" and db.scalar(
                select(CandidateWorkspaceMessageModel.message_id).where(
                    CandidateWorkspaceMessageModel.tenant_id == tenant_id,
                    CandidateWorkspaceMessageModel.session_id == session_key,
                    CandidateWorkspaceMessageModel.role == "candidate",
                ).limit(1)
            ) is not None:
                raise CandidateWorkspaceMessageConflictError(
                    "candidate_workspace_message_interaction_invalid"
                )
            context = CandidateWorkspaceContextItemModel
            locked = {}
            if ordered_context_ids:
                rows = db.scalars(select(context).where(
                    context.tenant_id == tenant_id, context.session_id == session_key,
                    context.context_item_id.in_(ordered_context_ids),
                ).order_by(context.context_item_id).with_for_update())
                locked = {row.context_item_id: row for row in rows}
            for context_item_id in ordered_context_ids:
                context_row = locked.get(context_item_id)
                if (
                    context_row is None
                    or context_row.removed_at is not None
                    or context_row.consumed_by_request_message_id is not None
                    or context_row.created_by_subject != created_by_subject
                ):
                    raise CandidateWorkspaceContextError(
                        "candidate_workspace_context_unavailable"
                    )
                context_rows.append(context_row)
            if question_message_id is not None:
                existing_answers = db.execute(
                    select(CandidateWorkspaceMessageModel).where(
                        CandidateWorkspaceMessageModel.tenant_id == tenant_id,
                        CandidateWorkspaceMessageModel.session_id == session_key,
                        CandidateWorkspaceMessageModel.role == "candidate",
                    )
                ).scalars()
                for existing in existing_answers:
                    existing_metadata = existing.metadata_json
                    if (
                        not isinstance(existing_metadata, dict)
                        or existing_metadata.get("interaction_type")
                        != "question_answer"
                        or existing_metadata.get("question_message_id")
                        != question_message_id
                    ):
                        continue
                    if existing.body != body or existing_metadata != metadata:
                        raise CandidateWorkspaceMessageConflictError(
                            "assistant_question_already_answered"
                        )
                    return {
                        "message_id": existing.message_id,
                        "tenant_id": existing.tenant_id,
                        "session_id": existing.session_id,
                        "role": existing.role,
                        "body": existing.body,
                        "metadata": deepcopy(existing_metadata),
                        "seq": existing.seq,
                        "created_by_actor": existing.created_by_actor,
                        "created_at": existing.created_at.isoformat(),
                    }
            current_max = db.execute(
                select(func.max(CandidateWorkspaceMessageModel.seq)).where(
                    CandidateWorkspaceMessageModel.tenant_id == tenant_id,
                    CandidateWorkspaceMessageModel.session_id == session_key,
                )
            ).scalar()
            seq = int(current_max or 0) + 1
            row = CandidateWorkspaceMessageModel(
                message_id=message_id,
                tenant_id=tenant_id,
                session_id=session_key,
                role=role,
                body=body,
                metadata_json=deepcopy(metadata),
                seq=seq,
                created_by_actor=created_by_actor,
                created_at=created_at,
            )
            db.add(row)
            db.flush()
            for context_row in context_rows:
                context_row.consumed_by_request_message_id = message_id
            # The sources attached to this message (L346) are recorded with it, in this transaction. The key is
            # workspace_source_attachments.ATTACHED_ARTIFACT_IDS, repeated here because repositories import no services.
            attached = [str(artifact_id) for artifact_id in metadata.get("attached_artifact_ids") or []]
            earlier = {
                str(artifact_id)
                for prior in db.execute(
                    select(CandidateWorkspaceMessageModel.metadata_json).where(
                        CandidateWorkspaceMessageModel.tenant_id == tenant_id,
                        CandidateWorkspaceMessageModel.session_id == session_key,
                        CandidateWorkspaceMessageModel.role == "candidate",
                        CandidateWorkspaceMessageModel.seq < seq,
                    )
                ).scalars()
                for artifact_id in (prior or {}).get("attached_artifact_ids") or []
            } if attached else set()
            self._append_candidate_workspace_tool_events(
                db,
                tenant_id=tenant_id,
                session_id=session_key,
                events=build_stream_events(
                    [{
                        "event_type": "workspace_message_appended",
                        "payload": {
                            "message_id": message_id,
                            "role": role,
                            "seq": seq,
                            **(event_payload or {}),
                        },
                    }, *({
                        "event_type": "workspace_source_attached",
                        "payload": {"artifact_id": artifact_id, "message_id": message_id,
                                    "reattached": artifact_id in earlier},
                        "producer_event_id": f"workspace-source-attached:{message_id}:{artifact_id}",
                    } for artifact_id in attached)],
                    producer=(
                        "assistant"
                        if created_by_actor == "assistant"
                        else "candidate_workspace_system"
                        if created_by_actor == "system"
                        else "candidate_workspace"
                    ),
                ),
            )
            db.commit()
        return {
            "message_id": message_id,
            "tenant_id": tenant_id,
            "session_id": session_key,
            "role": role,
            "body": body,
            "metadata": deepcopy(metadata),
            "seq": seq,
            "created_by_actor": created_by_actor,
            "created_at": created_at.isoformat(),
        }

    def append_candidate_workspace_assistant_reply(
        self,
        *,
        session_id: Any,
        message_id: str,
        body: str,
        metadata: dict[str, Any],
        created_at: datetime,
        assistant_evidence_event: dict[str, Any],
        turn_completed_event: dict[str, Any],
        guard: Callable[[list[dict[str, Any]]], None] | None = None,
    ) -> dict[str, Any]:
        """Persist an assistant reply and its turn terminal atomically.

        Under the session row lock, ``guard`` re-reads the committed stream and
        vetoes (by raising) when a cancel marker for the turn has already
        landed. A veto rolls the whole batch back, so the reply's evidence, the
        message row, its ``workspace_message_appended`` event, and the
        ``assistant_turn_completed`` terminal are written together or not at
        all — closing the window where a reply persisted before the guarded
        terminal could orphan ahead of the cancelled outcome.
        """
        session_key = _to_storage_key(session_id)
        with self._tenant_session_factory() as db:
            tenant_id = db.execute(
                select(SessionModel.tenant_id)
                .where(SessionModel.id == session_key)
                .with_for_update()
            ).scalar_one_or_none()
            if tenant_id is None:
                raise RuntimeError("session_not_found")
            if guard is not None:
                guard(
                    [
                        {
                            "event_type": event_row.event_type,
                            "payload": event_row.payload,
                        }
                        for event_row in db.execute(
                            select(EventLogModel)
                            .where(EventLogModel.session_id == session_key)
                            .order_by(EventLogModel.stream_position.asc())
                        )
                        .scalars()
                        .all()
                    ]
                )
            current_max = db.execute(
                select(func.max(CandidateWorkspaceMessageModel.seq)).where(
                    CandidateWorkspaceMessageModel.tenant_id == tenant_id,
                    CandidateWorkspaceMessageModel.session_id == session_key,
                )
            ).scalar()
            seq = int(current_max or 0) + 1
            db.add(
                CandidateWorkspaceMessageModel(
                    message_id=message_id,
                    tenant_id=tenant_id,
                    session_id=session_key,
                    role="assistant",
                    body=body,
                    metadata_json=deepcopy(metadata),
                    seq=seq,
                    created_by_actor="assistant",
                    created_at=created_at,
                )
            )
            db.flush()
            self._append_candidate_workspace_tool_events(
                db,
                tenant_id=tenant_id,
                session_id=session_key,
                events=build_stream_events(
                    [
                        assistant_evidence_event,
                        {
                            "event_type": "workspace_message_appended",
                            "payload": {
                                "message_id": message_id,
                                "role": "assistant",
                                "seq": seq,
                                **({"interaction_type": metadata["interaction_type"]}
                                   if metadata.get("interaction_type") is not None else {}),
                            },
                        },
                        turn_completed_event,
                    ],
                    producer="assistant",
                ),
            )
            db.commit()
        return {
            "message_id": message_id,
            "tenant_id": tenant_id,
            "session_id": session_key,
            "role": "assistant",
            "body": body,
            "metadata": deepcopy(metadata),
            "seq": seq,
            "created_by_actor": "assistant",
            "created_at": created_at.isoformat(),
        }
