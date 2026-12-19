"""Seed incomplete submission states that the atomic submission path cannot create."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select

from app.core.assessment_runs_common import _now, _timestamp_payload_value
from app.core.security import UserContext
from app.db.router import get_session_for_tenant
from app.models.sessions import SessionModel
from app.schemas.jobs import JobAccepted
from app.schemas.sessions import Session
from app.services.assessment_runs_records import _optional_participant_by_session, _update_participant_session_fields
from app.services.score_submission import add_live_score_job, announce_live_score_job


def persist_assessment_submission(
    session_id: UUID,
    *,
    tenant_id: str,
    submitted_at: datetime | str | None = None,
) -> None:
    participant_payload = _optional_participant_by_session(session_id, tenant_id=tenant_id)
    if participant_payload is None:
        return
    timestamp = participant_payload.get("submitted_at") or _timestamp_payload_value(submitted_at) or _now().isoformat()
    _update_participant_session_fields(
        session_id,
        tenant_id=tenant_id,
        updates={"submitted_at": timestamp},
    )


def persist_assessment_score_job(
    session_id: UUID,
    *,
    tenant_id: str,
    score_job_id: UUID | str,
) -> None:
    _update_participant_session_fields(
        session_id,
        tenant_id=tenant_id,
        updates={"score_job_id": str(score_job_id)},
    )


def ensure_live_score_job_for_session(
    *,
    session: Session,
    user: UserContext,
) -> JobAccepted:
    """Create or return the submit-owned live score job, for test fixtures only.

    The job and the participant score_job_id commit separately. The debrief heal uses finalize_submission
    repair mode instead, which inserts only for a submitted assessment row and also writes the mirror.
    """
    if session.tenant_id != user.tenant_id:
        raise RuntimeError("session_tenant_mismatch")

    with get_session_for_tenant(user.tenant_id) as db:
        locked_session = db.execute(
            select(SessionModel.id)
            .where(SessionModel.tenant_id == user.tenant_id)
            .where(SessionModel.id == str(session.id))
            .with_for_update()
        ).scalar_one_or_none()
        if locked_session is None:
            raise RuntimeError("session_not_found")
        accepted, max_attempts = add_live_score_job(db, session, created_by=user.user_id)
        db.commit()
    if max_attempts is not None:
        announce_live_score_job(user.tenant_id, str(session.id), accepted, max_attempts)

    persist_assessment_score_job(
        session.id,
        tenant_id=user.tenant_id,
        score_job_id=accepted.job_id,
    )
    return accepted
