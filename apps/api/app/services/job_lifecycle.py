"""Job lifecycle transitions and fences that the core runner and scope modules share."""

from __future__ import annotations

from datetime import datetime
import json
import logging
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update

from app.core.config import get_settings
from app.db.router import get_session_for_tenant
from app.models.entities import ScoreRunModel
from app.models.jobs import JobAttemptModel, JobAttemptStatus, JobRunModel, JobRunStatus
from app.schemas.jobs import JobStatus

logger = logging.getLogger("aiw.jobs")

ERROR_CODE_LEASE_EXPIRED = "lease_expired"


def job_attempt_is_current(
    db, *, tenant_id: str, job_id: str | None, attempt_no: int, write: str, lock: bool,
) -> bool:
    """Return whether ``attempt_no`` still runs ``job_id``; log the refused ``write`` when it does not.

    A claim raises ``attempt_count`` under the job row lock, so a running job at the
    same attempt number is the same claim and the same owner. With ``lock`` the job row
    stays locked until the caller commits, so no claim can supersede the attempt before
    its write lands; take it before any domain row lock. Without ``lock`` the caller
    must already hold the job row in another session (the runner's failure path).
    """
    query = (
        select(JobRunModel.attempt_count)
        .where(JobRunModel.tenant_id == tenant_id)
        .where(JobRunModel.id == job_id)
        .where(JobRunModel.status == JobRunStatus.RUNNING)
    )
    if db.scalar(query.with_for_update() if lock else query) == attempt_no:
        return True
    logger.info(json.dumps({
        "event": "job_attempt_write_refused", "job_id": job_id, "tenant_id": tenant_id,
        "attempt_no": attempt_no, "write": write,
    }))
    return False


def interrupt_lost_attempts(db, *, tenant_id: str, job_id: str, below: int, now: datetime) -> None:
    """Close running attempts numbered below ``below`` as ``lease_expired``: a later claim took the job from each."""
    db.execute(
        update(JobAttemptModel).where(JobAttemptModel.tenant_id == tenant_id).where(JobAttemptModel.job_id == job_id)
        .where(JobAttemptModel.attempt_no < below).where(JobAttemptModel.status == JobAttemptStatus.RUNNING)
        .values(status=JobAttemptStatus.INTERRUPTED, error_code=ERROR_CODE_LEASE_EXPIRED, completed_at=now)
    )


def return_job_to_pending(db, *fence: Any, now: datetime, **values: Any) -> bool:
    """Return one job to pending in one conditional update; False means ``fence`` no longer matches.

    The caller's fence names the job and the state it leaves. ``values`` holds the
    fields that the caller resets beyond the queue and lease fields.
    """
    updated = db.execute(
        update(JobRunModel).where(*fence).values(
            status=JobRunStatus.PENDING, next_attempt_at=now, updated_at=now,
            lease_owner=None, lease_expires_at=None, completed_at=None, **values,
        )
    )
    return updated.rowcount == 1


def requeue_permanently_failed_job(
    job_id: UUID,
    tenant_id: str,
    *,
    request_id: str | None,
) -> JobStatus | None:
    from app.services.jobs import JOB_TYPES, JobNotFailedPermanentError, _job_status_from_row, _log_job_event, _now

    now = _now()
    with get_session_for_tenant(tenant_id) as db:
        row = (
            db.execute(
                select(JobRunModel)
                .where(JobRunModel.id == str(job_id))
                .where(JobRunModel.tenant_id == tenant_id)
            )
            .scalars()
            .one_or_none()
        )
        if row is None:
            return None
        if row.status != JobRunStatus.FAILED_PERMANENT:
            raise JobNotFailedPermanentError

        spec = JOB_TYPES.get(row.job_type)
        if spec and spec.before_requeue:
            spec.before_requeue(db, row)
        # Older requeues reset the counter without removing persisted attempts.
        attempt_count = max(
            row.attempt_count,
            db.scalar(
                select(func.max(ScoreRunModel.job_attempt))
                .where(ScoreRunModel.tenant_id == tenant_id)
                .where(ScoreRunModel.job_id == row.id)
            ) or 0,
            db.scalar(
                select(func.max(JobAttemptModel.attempt_no))
                .where(JobAttemptModel.tenant_id == tenant_id)
                .where(JobAttemptModel.job_id == row.id)
            ) or 0,
        )
        default_retry_budget = get_settings().worker_max_attempts_default
        retry_budget = spec.max_attempts if spec and spec.max_attempts is not None else default_retry_budget
        if not return_job_to_pending(
            db,
            JobRunModel.id == str(job_id),
            JobRunModel.tenant_id == tenant_id,
            JobRunModel.status == JobRunStatus.FAILED_PERMANENT,
            now=now,
            error_code=None,
            error_detail=None,
            attempt_count=attempt_count,
            max_attempts=attempt_count + retry_budget,
        ):
            db.rollback()
            raise JobNotFailedPermanentError
        db.commit()
        db.refresh(row)
        status = _job_status_from_row(row)

    _log_job_event(
        event="job_requeued",
        job_id=row.id,
        tenant_id=row.tenant_id,
        job_type=row.job_type,
        status=row.status,
        attempt_count=row.attempt_count,
        max_attempts=row.max_attempts,
        request_id=request_id,
    )
    return status
