from __future__ import annotations

from datetime import datetime
from typing import cast
from uuid import uuid4

from sqlalchemy import CursorResult, Row, and_, case, literal, or_, select, update
from sqlalchemy.orm import Session

from app.models.jobs import JobAttemptModel, JobAttemptStatus, JobRunModel, JobRunStatus
from app.services.job_lifecycle import interrupt_lost_attempts


INTERACTIVE_JOB_TYPE = "feedback_chat_reply"
EXPORT_JOB_TYPE = "research_export"
# These jobs call no model. One worker slot takes only these, so scores that fill the other slots cannot hold them.
MODEL_FREE_JOB_TYPES = frozenset({"assessment_autorevoke", EXPORT_JOB_TYPE, "send_email", "session_timebox_sweep"})


def _ready_job_clause(now: datetime):
    # Generic plans need literal statuses to match the partial queue indexes.
    return or_(
        JobRunModel.status == literal(JobRunStatus.PENDING, literal_execute=True),
        and_(
            JobRunModel.status == literal(JobRunStatus.RETRYING, literal_execute=True),
            JobRunModel.next_attempt_at.is_not(None),
            JobRunModel.next_attempt_at <= now,
        ),
        and_(
            JobRunModel.status == literal(JobRunStatus.RUNNING, literal_execute=True),
            JobRunModel.lease_expires_at.is_not(None),
            JobRunModel.lease_expires_at <= now,
        ),
    )


def claim_job(
    db: Session,
    *,
    worker_id: str,
    now: datetime,
    lease_expires_at: datetime,
    supported_job_types: frozenset[str],
    slot_types: frozenset[str] | None,
) -> tuple[Row, str] | None:
    eligible_types = supported_job_types if slot_types is None else supported_job_types & slot_types
    candidate = (
        db.execute(
            select(
                JobRunModel.id,
                JobRunModel.tenant_id,
                JobRunModel.job_type,
                JobRunModel.status,
                JobRunModel.attempt_count,
                JobRunModel.created_at,
                JobRunModel.next_attempt_at,
                JobRunModel.lease_expires_at,
                JobRunModel.trace_parent,
            )
            .where(_ready_job_clause(now))
            .where(JobRunModel.job_type.in_(eligible_types))
            .where(
                or_(
                    JobRunModel.lease_owner.is_(None),
                    JobRunModel.lease_expires_at.is_(None),
                    JobRunModel.lease_expires_at <= now,
                )
            )
            # A chat reply is interactive: claim it before queued score and classify work (L139 queue wait).
            # Staff wait for an export file, and an export calls no model: claim it before that work too.
            .order_by(
                case(
                    (JobRunModel.job_type == INTERACTIVE_JOB_TYPE, 0),
                    (JobRunModel.job_type == EXPORT_JOB_TYPE, 1),
                    else_=2,
                ),
                JobRunModel.created_at.asc(),
            )
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        .first()
    )
    if candidate is None:
        return None

    next_attempt_no = int(candidate.attempt_count) + 1
    # The row stays locked until commit; rechecking status can choose
    # a growing queue index instead of this unique-key lookup.
    updated = db.execute(
        update(JobRunModel)
        .where(JobRunModel.id == candidate.id)
        .where(JobRunModel.tenant_id == candidate.tenant_id)
        .values(
            attempt_count=next_attempt_no,
            status=JobRunStatus.RUNNING,
            started_at=now,
            updated_at=now,
            next_attempt_at=None,
            lease_owner=worker_id,
            lease_expires_at=lease_expires_at,
        )
    )
    if cast(CursorResult, updated).rowcount != 1:
        raise RuntimeError("job_claim_lost_locked_row")
    interrupt_lost_attempts(db, tenant_id=candidate.tenant_id, job_id=candidate.id, below=next_attempt_no, now=now)

    attempt_id = str(uuid4())
    db.add(
        JobAttemptModel(
            id=attempt_id,
            tenant_id=candidate.tenant_id,
            job_id=str(candidate.id),
            attempt_no=next_attempt_no,
            status=JobAttemptStatus.RUNNING,
            error_code=None,
            error_detail=None,
            started_at=now,
            completed_at=None,
        )
    )
    db.commit()
    return candidate, attempt_id
