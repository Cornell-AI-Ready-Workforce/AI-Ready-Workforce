from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select

from app.db.router import get_session_for_tenant
from app.models.events import EventLogModel
from app.models.model_calls import LLMCallRecordModel
from app.models.sessions import SessionModel
from app.repositories.store import store


class StreamSliceError(ValueError):
    """The authoritative session evidence slice is absent or malformed."""


@dataclass(frozen=True)
class StreamSlice:
    session_id: str
    tenant_id: str
    events: list[dict]
    messages: list[dict]
    artifact_revisions: list[dict]
    change_sets: list[dict]
    llm_call_records: list[dict]
    context_items: list[dict] = field(default_factory=list)


_EVENT_STRING_FIELDS = (
    "id",
    "event_type",
    "created_at",
    "occurred_at",
    "schema_version",
    "actor",
    "producer",
    "trust_class",
    "producer_event_id",
)
_CHANGE_SET_STATUSES = {
    "pending",
    "superseded",
    "allowed",
    "denied",
    "applied",
    "apply_failed",
    "stale",
}


def _non_empty_string(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _timestamp(value: object) -> bool:
    return isinstance(value, datetime) or _non_empty_string(value)


def validate_stream_slice(stream: StreamSlice) -> None:
    if not isinstance(stream, StreamSlice):
        raise StreamSliceError("malformed_stream_slice")
    if not stream.session_id or not stream.tenant_id:
        raise StreamSliceError("malformed_stream_slice")
    collections = (
        stream.events,
        stream.messages,
        stream.artifact_revisions,
        stream.change_sets,
        stream.llm_call_records,
        stream.context_items,
    )
    if any(not isinstance(items, list) or any(not isinstance(item, dict) for item in items) for items in collections):
        raise StreamSliceError("malformed_stream_slice")

    positions: list[int] = []
    for event in stream.events:
        position = event.get("stream_position")
        if (
            type(position) is not int
            or position < 1
            or not isinstance(event.get("payload"), dict)
            or any(
                not isinstance(event.get(field), str) or not event[field].strip()
                for field in _EVENT_STRING_FIELDS
            )
        ):
            raise StreamSliceError("malformed_stream_event")
        positions.append(position)
    if positions != list(range(1, len(positions) + 1)):
        raise StreamSliceError("malformed_stream_order")

    for rows in (
        stream.messages,
        stream.artifact_revisions,
        stream.change_sets,
        stream.llm_call_records,
        stream.context_items,
    ):
        for row in rows:
            row_tenant_id = row.get("tenant_id") or row.get("organization_id")
            if (
                str(row.get("session_id")) != stream.session_id
                or str(row_tenant_id) != stream.tenant_id
            ):
                raise StreamSliceError("cross_session_stream_row")

    message_positions = [message.get("seq") for message in stream.messages]
    if any(type(position) is not int or position < 1 for position in message_positions):
        raise StreamSliceError("malformed_message_sequence")
    if message_positions != list(range(1, len(message_positions) + 1)):
        raise StreamSliceError("malformed_message_sequence")
    for message in stream.messages:
        if (
            message.get("role") not in {"candidate", "assistant"}
            or not isinstance(message.get("body"), str)
            or not isinstance(message.get("created_at"), (str, datetime))
        ):
            raise StreamSliceError("malformed_workspace_message")
    for revision in stream.artifact_revisions:
        if (
            not _non_empty_string(revision.get("revision_id"))
            or not _non_empty_string(revision.get("artifact_id"))
            or type(revision.get("revision_number")) is not int
            or revision["revision_number"] < 1
            or not _non_empty_string(revision.get("content_hash"))
            or not _timestamp(revision.get("created_at"))
        ):
            raise StreamSliceError("malformed_artifact_revision")
    for change_set in stream.change_sets:
        if (
            not _non_empty_string(change_set.get("changeset_id"))
            or change_set.get("status") not in _CHANGE_SET_STATUSES
            or not isinstance(change_set.get("operations"), list)
            or not _timestamp(change_set.get("created_at"))
        ):
            raise StreamSliceError("malformed_change_set")
    for record in stream.llm_call_records:
        if (
            not _non_empty_string(record.get("id"))
            or not _timestamp(record.get("created_at"))
        ):
            raise StreamSliceError("malformed_llm_call_record")


def _row_family_for_session(
    db,
    row_map,
    *,
    session_id: str,
    tenant_id: str,
) -> list[dict[str, Any]]:
    model = row_map._model_cls
    rows = (
        db.execute(
            select(model).where(
                model.session_id == session_id,
                model.tenant_id == tenant_id,
            )
        )
        .scalars()
        .all()
    )
    return [row_map._serialize_row(row) for row in rows]


def load_stream_slice(session_id, *, tenant_id: str, progress: bool = False) -> StreamSlice:
    session_key = str(session_id)
    with get_session_for_tenant(tenant_id) as db:
        if db.get_bind().dialect.name == "postgresql":
            db.connection(
                execution_options={"isolation_level": "REPEATABLE READ"}
            )
        # Non-PostgreSQL development fixtures retain their dialect's default
        # isolation; every read still shares this one transaction.
        session_tenant_id = db.execute(
            select(SessionModel.tenant_id).where(
                SessionModel.id == session_key,
                SessionModel.tenant_id == tenant_id,
            )
        ).scalar_one_or_none()
        if session_tenant_id != tenant_id:
            raise StreamSliceError("session_not_found")

        messages = [] if progress else _row_family_for_session(
            db,
            store.candidate_workspace_messages,
            session_id=session_key,
            tenant_id=tenant_id,
        )
        artifact_revisions = [] if progress else _row_family_for_session(
            db,
            store.candidate_workspace_artifact_revisions,
            session_id=session_key,
            tenant_id=tenant_id,
        )
        change_sets = _row_family_for_session(
            db,
            store.candidate_workspace_change_sets,
            session_id=session_key,
            tenant_id=tenant_id,
        )
        # Projections validate identity/order and build turn progress (L530); replay bodies and
        # request parameters belong to the replay/export readers, not workspace polls.
        llm_call_records = [] if progress else [dict(row) for row in db.execute(select(
            LLMCallRecordModel.id, LLMCallRecordModel.tenant_id,
            LLMCallRecordModel.session_id, LLMCallRecordModel.created_at,
            LLMCallRecordModel.assistant_turn_id, LLMCallRecordModel.step_index,
            LLMCallRecordModel.latency_ms, LLMCallRecordModel.thought_heading,
        ).where(
            LLMCallRecordModel.session_id == session_key,
            LLMCallRecordModel.tenant_id == tenant_id,
        )).mappings()]
        context_items = [] if progress else _row_family_for_session(
            db,
            store.candidate_workspace_context_items,
            session_id=session_key,
            tenant_id=tenant_id,
        )
        event_rows = (
            db.execute(
                select(EventLogModel)
                .where(
                    EventLogModel.session_id == session_key,
                    EventLogModel.tenant_id == tenant_id,
                )
                .order_by(EventLogModel.stream_position.asc())
            )
            .scalars()
            .all()
        )
        events = [store.session_events._serialize(row) for row in event_rows]
    stream = StreamSlice(
        session_id=session_key,
        tenant_id=tenant_id,
        events=events,
        context_items=sorted(context_items, key=lambda item: (str(item['created_at']), item['context_item_id'])),
        messages=sorted(messages, key=lambda item: int(item.get("seq") or 0)),
        artifact_revisions=sorted(
            artifact_revisions,
            key=lambda item: (str(item.get("created_at") or ""), int(item.get("revision_number") or 0)),
        ),
        change_sets=sorted(change_sets, key=lambda item: str(item.get("created_at") or "")),
        llm_call_records=sorted(
            llm_call_records,
            key=lambda item: (str(item.get("created_at") or ""), str(item.get("id") or "")),
        ),
    )
    # The progress projector validates after the poll's final 304 check.
    if not progress:
        validate_stream_slice(stream)
    return stream


def stream_position_for(stream: StreamSlice) -> int | None:
    validate_stream_slice(stream)
    positions = [
        int(event["stream_position"])
        for event in stream.events
        if event.get("stream_position") is not None
    ]
    return max(positions) if positions else None
