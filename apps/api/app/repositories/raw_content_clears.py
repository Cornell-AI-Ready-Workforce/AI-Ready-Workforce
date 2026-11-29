"""Raw-content purge reads and writes in the caller's transaction; the caller holds the session row lock."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select, update

from app.events.registry import build_stream_events
from app.models.entities import FeedbackChatMessageModel
from app.models.events import EventLogModel
from app.models.sessions import DeliverableModel, OralResponseModel, SessionModel
from app.models.workspace import CandidateWorkspaceArtifactRevisionModel
from app.repositories.sql_store_domains.workspace_tools import SQLWorkspaceToolsMixin


def lock_purge_session(db: Any, *, tenant_id: str, session_id: str) -> SessionModel | None:
    return db.execute(select(SessionModel).where(
        SessionModel.id == session_id, SessionModel.tenant_id == tenant_id,
    ).with_for_update()).scalar_one_or_none()


def retained_deliverables(db: Any, *, tenant_id: str, session_id: str) -> list[DeliverableModel]:
    rows = db.execute(select(DeliverableModel).where(
        DeliverableModel.tenant_id == tenant_id, DeliverableModel.session_id == session_id,
    ).order_by(DeliverableModel.id)).scalars().all()
    return [row for row in rows if row.raw_content_retained is True
            and (bool(str(row.content_markdown or "").strip()) or bool(row.content_json))]


def clear_deliverables(rows: list[DeliverableModel], *, at: datetime) -> None:
    for row in rows:
        row.content_markdown, row.content_json, row.raw_content_retained, row.updated_at = "", {}, False, at


def retained_oral_responses(db: Any, *, tenant_id: str, session_id: str) -> list[OralResponseModel]:
    rows = db.execute(select(OralResponseModel).where(
        OralResponseModel.tenant_id == tenant_id, OralResponseModel.session_id == session_id,
    ).order_by(OralResponseModel.id)).scalars().all()
    return [row for row in rows if bool(str(row.transcript_text or "").strip())
            or bool(row.audio_blob_b64) or row.audio_retained is True]


def clear_oral_responses(rows: list[OralResponseModel], *, at: datetime) -> None:
    for row in rows:
        row.transcript_text, row.audio_blob_b64, row.audio_retained, row.updated_at = "", None, False, at


def count_retained_revisions(db: Any, *, tenant_id: str, session_id: str) -> int:
    model = CandidateWorkspaceArtifactRevisionModel
    return int(db.scalar(select(func.count()).select_from(model).where(
        model.tenant_id == tenant_id, model.session_id == session_id, model.content.is_not(None),
    )) or 0)


def purge_feedback_chat_text(db: Any, *, tenant_id: str, session_id: str, dry_run: bool = False) -> int:
    """Count the session's chat messages that hold text and clear the text unless dry_run.

    `text` is NOT NULL, so a cleared message holds "" as a cleared oral transcript does; id, role, status,
    created_at and llm_call_id stay.
    """
    model = FeedbackChatMessageModel
    retained = (model.tenant_id == tenant_id, model.session_id == session_id, model.text != "")
    if dry_run:
        return int(db.scalar(select(func.count()).select_from(model).where(*retained)) or 0)
    return int(db.execute(update(model).where(*retained).values(text="")).rowcount or 0)


def has_purge_event(db: Any, *, tenant_id: str, session_id: str) -> bool:
    return db.scalar(select(EventLogModel.id).where(
        EventLogModel.tenant_id == tenant_id, EventLogModel.session_id == session_id,
        EventLogModel.event_type == "raw_content_purged",
    ).limit(1)) is not None


def append_purge_event(db: Any, *, tenant_id: str, session_id: str, payload: dict[str, Any]) -> None:
    """Append raw_content_purged at the next stream position; the session row lock keeps positions gap-free."""
    events = build_stream_events([{"event_type": "raw_content_purged", "payload": payload}], producer="retention")
    SQLWorkspaceToolsMixin._append_candidate_workspace_tool_events(
        db, tenant_id=tenant_id, session_id=session_id, events=events)
    db.flush()
