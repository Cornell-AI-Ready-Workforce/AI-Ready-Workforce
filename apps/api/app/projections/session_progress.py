from __future__ import annotations

from datetime import datetime

from app.schemas.sessions import Session
from app.projections.stream import StreamSlice, StreamSliceError, validate_stream_slice

def _validate_session(stream: StreamSlice, session: Session) -> None:
    validate_stream_slice(stream)
    if str(session.id) != stream.session_id or session.tenant_id != stream.tenant_id:
        raise StreamSliceError("session_stream_mismatch")

def session_progress(
    stream: StreamSlice,
    *,
    session: Session,
    flow_config: dict | None = None,
) -> list[dict]:
    _validate_session(stream, session)
    changesets_by_id: dict[str, dict] = {}
    for changeset in stream.change_sets:
        changeset_id = str(changeset.get("changeset_id") or "").strip()
        if not changeset_id or changeset_id in changesets_by_id:
            raise StreamSliceError("malformed_applied_changeset_progress")
        changesets_by_id[changeset_id] = changeset

    applied_events_by_changeset: dict[str, list[dict]] = {}
    for event in stream.events:
        if event.get("event_type") != "changeset_applied":
            continue
        payload = event.get("payload")
        changeset_id = (
            str(payload.get("changeset_id") or "").strip()
            if isinstance(payload, dict)
            else ""
        )
        changeset = changesets_by_id.get(changeset_id)
        if (
            changeset is None
            or changeset.get("status") != "applied"
            or payload.get("status") != "applied"
            or payload.get("summary") != changeset.get("summary")
            or type(payload.get("operation_count")) is not int
            or payload.get("operation_count")
            != len(changeset.get("operations") or [])
        ):
            raise StreamSliceError("malformed_applied_changeset_progress")
        applied_events_by_changeset.setdefault(changeset_id, []).append(event)

    applied = sorted(
        (
            changeset
            for changeset in stream.change_sets
            if changeset.get("status") == "applied"
        ),
        key=lambda item: (
            str(item.get("applied_at") or ""),
            str(item.get("changeset_id") or ""),
        ),
    )
    progress: list[dict] = []
    for changeset in applied:
        changeset_id = str(changeset.get("changeset_id") or "").strip()
        summary = str(changeset.get("summary") or "").strip()
        applied_at = changeset.get("applied_at")
        if (
            not changeset_id
            or not summary
            or not (
                isinstance(applied_at, datetime)
                or (isinstance(applied_at, str) and bool(applied_at.strip()))
            )
            or len(applied_events_by_changeset.get(changeset_id, [])) != 1
        ):
            raise StreamSliceError("malformed_applied_changeset_progress")
        progress.append(
            {
                "key": changeset_id,
                "label": summary,
                "state": "done",
            }
        )
    return progress
