from __future__ import annotations


def retain_feedback_content(db, *, tenant_id: str, session_id: str, instance_id: str, content: dict) -> bool:
    """Called inside the event appender's locked transaction; never retain opted-out bodies."""
    from sqlalchemy import select
    from sqlalchemy.orm import load_only
    from app.models.sessions import SessionModel

    row = db.scalar(select(SessionModel).options(load_only(
        SessionModel.policy, SessionModel.raw_content_purged_at, SessionModel.feedback_instance_content,
    )).where(SessionModel.id == session_id, SessionModel.tenant_id == tenant_id))
    if row is None:
        raise RuntimeError("feedback_session_unavailable")
    if not row.policy.get("raw_content_opt_in", False) or row.raw_content_purged_at is not None:
        return False
    row.feedback_instance_content = {**(row.feedback_instance_content or {}), instance_id: content}
    return True
