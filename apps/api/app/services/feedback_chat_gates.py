"""The feedback chat gates: tenant-scoped reads and the session row lock, split from feedback_chat for its size baseline."""
from fastapi import HTTPException
from sqlalchemy import literal, select

from app.models.assessments import AssessmentParticipantModel
from app.models.events import EventLogModel
from app.models.sessions import SessionModel


def _chat_task(session):
    return session.policy.get('attempt_index') == 1 or session.policy.get('attempt_role') == 'single'


def _next_attempt(session_id, tenant_id):
    return select(AssessmentParticipantModel.id).where(
        AssessmentParticipantModel.organization_id == tenant_id,
        AssessmentParticipantModel.source_session_id == str(session_id),
        AssessmentParticipantModel.session_id.is_not(None),
    )


def _task_two_launched(db, session_id, tenant_id):
    return db.scalar(_next_attempt(session_id, tenant_id).limit(1)) is not None


def _closed(db, session_id, tenant_id):
    return db.scalar(select(EventLogModel.id).where(EventLogModel.tenant_id == tenant_id,
        EventLogModel.session_id == str(session_id), EventLogModel.event_type == "feedback_chat_closed").limit(1)) is not None


def _served_payload(db, session_id, tenant_id):
    return db.scalar(select(EventLogModel.payload).where(EventLogModel.tenant_id == tenant_id,
        EventLogModel.session_id == str(session_id), EventLogModel.event_type == "feedback_instance_served")
        .order_by(EventLogModel.stream_position).limit(1))


def _lock_purged(db, session_id, tenant_id):
    """Lock the session row (the chat's first lock) and say whether the raw-content purge has committed for it."""
    return db.execute(select(SessionModel.raw_content_purged_at).where(SessionModel.id == str(session_id),
        SessionModel.tenant_id == tenant_id).with_for_update()).scalar_one() is not None


def _conflict(reason: str) -> HTTPException:
    return HTTPException(409, detail={"detail": reason, "error_code": reason})


def _purged() -> HTTPException:
    return HTTPException(410, detail="feedback_instance_content_unavailable")  # first_served_feedback's refusal


def _lock_open(db, session_id, tenant_id) -> bool:
    """After taking the session lock, check access and report whether the chat already opened."""
    if _lock_purged(db, session_id, tenant_id):
        raise _purged()
    # Read after any competing launch has committed, in a new statement under the lock.
    events = select(EventLogModel.event_type).where(
        EventLogModel.tenant_id == tenant_id, EventLogModel.session_id == str(session_id),
        EventLogModel.event_type.in_(("feedback_chat_closed", "feedback_chat_opened")),
    )
    launched = select(literal("feedback_chat_closed")).where(_next_attempt(session_id, tenant_id).exists())
    flags = set(db.scalars(events.union_all(launched)))
    if "feedback_chat_closed" in flags:
        raise _conflict("feedback_chat_closed")
    return "feedback_chat_opened" in flags
