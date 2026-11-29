"""Submit-owned live score jobs derived from the frozen session instrument."""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import select

from app.core.config import get_settings
from app.core.request_context import get_request_id
from app.core.security import UserContext
from app.db.router import get_session_for_tenant
from app.models.jobs import JobRunModel
from app.models.sessions import SessionModel
from app.schemas.jobs import JobAccepted, JobStatus
from app.schemas.sessions import Session
from app.services.idempotency import set_cached
from app.services.instrument_snapshot import InstrumentSnapshotError, require_instrument_snapshot


def frozen_live_score_template_id(session: Session) -> str | None:
    """Return the session-frozen template identity, if the instrument has one."""
    instrument = require_instrument_snapshot(session.instrument_snapshot)
    raw_template_id = instrument.get("assessment_template_id")
    if raw_template_id is None:
        return None
    if not isinstance(raw_template_id, str) or not raw_template_id.strip():
        raise InstrumentSnapshotError(
            "session_instrument_snapshot_malformed:assessment_template_id"
        )
    return raw_template_id.strip()


def add_live_score_job(db, session: Session, *, created_by: str) -> tuple[JobAccepted, int | None]:
    """Return the submit-owned live score job, adding it when missing, in the caller's transaction.

    The caller holds the session row lock, which serializes submit, freeze and the heal callers on
    PostgreSQL; the idempotency key keeps one job per session. The payload is derived only from the
    frozen session instrument. The int is the new job's max_attempts, None when the job existed.
    """
    session_id = str(session.id)
    template_id = frozen_live_score_template_id(session)
    existing = db.execute(
        select(JobRunModel)
        .where(JobRunModel.tenant_id == session.tenant_id)
        .where(JobRunModel.job_type == "score")
        .where(JobRunModel.target_type == "session")
        .where(JobRunModel.target_id == session_id)
        .where(JobRunModel.idempotency_scope == f"{session.tenant_id}:score")
        .where(JobRunModel.idempotency_key == f"score-session-{session_id}")
        .limit(1)
    ).scalars().first()
    if existing is not None:
        return JobAccepted(job_id=UUID(existing.id), status=existing.status, submitted_at=existing.created_at), None
    from app.services.jobs import _now

    now = _now()
    job_id = uuid4()
    max_attempts = get_settings().worker_max_attempts_default
    request_payload = {"session_id": session_id, "mode": "live", "template_id": template_id}
    request_id = get_request_id()
    if request_id:
        request_payload["request_id"] = request_id
    db.add(JobRunModel(
        id=str(job_id), tenant_id=session.tenant_id, created_by=created_by, job_type="score",
        target_type="session", target_id=session_id, status="pending", request_payload=request_payload,
        result_payload=None, error_code=None, error_detail=None, attempt_count=0, max_attempts=max_attempts,
        idempotency_scope=f"{session.tenant_id}:score", idempotency_key=f"score-session-{session_id}",
        created_at=now, updated_at=now, started_at=None, completed_at=None, next_attempt_at=now,
        lease_owner=None, lease_expires_at=None,
    ))
    return JobAccepted(job_id=job_id, status="pending", submitted_at=now), max_attempts


def announce_live_score_job(tenant_id: str, session_id: str, accepted: JobAccepted, max_attempts: int) -> None:
    """After the commit that added the job: the idempotency cache entry and the job_submitted log line."""
    from app.services.jobs import _log_job_event

    set_cached(f"{tenant_id}:score", f"score-session-{session_id}", accepted.model_dump(mode="json"))
    _log_job_event(
        event="job_submitted", job_id=str(accepted.job_id), tenant_id=tenant_id, job_type="score",
        status="pending", attempt_count=0, max_attempts=max_attempts,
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

    from app.services.assessment_runs import persist_assessment_score_job

    persist_assessment_score_job(
        session.id,
        tenant_id=user.tenant_id,
        score_job_id=accepted.job_id,
    )
    return accepted


def get_submit_owned_live_score_job(
    tenant_id: str,
    *,
    session_id: str,
) -> JobStatus | None:
    """Return only the live score job created by assessment submission."""
    from app.services.jobs import _job_status_from_row

    with get_session_for_tenant(tenant_id) as db:
        row = (
            db.execute(
                select(JobRunModel)
                .where(JobRunModel.tenant_id == tenant_id)
                .where(JobRunModel.job_type == "score")
                .where(JobRunModel.target_type == "session")
                .where(JobRunModel.target_id == session_id)
                .where(JobRunModel.idempotency_scope == f"{tenant_id}:score")
                .where(
                    JobRunModel.idempotency_key
                    == f"score-session-{session_id}"
                )
                .limit(1)
            )
            .scalars()
            .first()
        )
    return _job_status_from_row(row) if row is not None else None
