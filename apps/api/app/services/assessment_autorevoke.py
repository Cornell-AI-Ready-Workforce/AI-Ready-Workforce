from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from app.core.candidate_session import CANDIDATE_MUTABLE_SESSION_STATUSES
from app.core.config import get_settings
from app.core.principal_context import PrincipalContext, get_current_principal, with_principal
from app.db.router import get_session_for_current_tenant
from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel
from app.models.entities import ReviewQueueModel
from app.models.jobs import JobRunModel
from app.models.organizations import OrganizationModel
from app.models.sessions import SessionModel
from app.core import assessment_runs_common as run_common
from app.core.assessment_runs_common import (
    ASSESSMENT_AUTOREVOKE_ACTOR_ID,
    ASSESSMENT_AUTOREVOKE_REASON,
    ASSESSMENT_JOURNEY_TTL_HOURS,
)
from app.services.assessment_runs_records import (
    _participant_payload_from_row,
    revoke_audit_exists,
)
from app.services.assessment_runs_access import (
    assessment_participant_expired,
)
from app.services.assessment_runs import (
    revoke_assessment_participant,
)
from app.services.job_dispatch import worker_principal_for_tenant

logger = logging.getLogger(__name__)
ASSESSMENT_AUTOREVOKE_JOB_TYPE = "assessment_autorevoke"


class AssessmentAutorevokeError(RuntimeError):
    def __init__(self, failures: int):
        self.failures = failures
        super().__init__(f"assessment_autorevoke_participant_failures:{failures}")


def autorevoke_current_tenant(*, dry_run: bool = False) -> int:
    principal = get_current_principal()
    if not isinstance(principal, PrincipalContext):
        raise RuntimeError("assessment_autorevoke_requires_tenant_principal")
    participant = AssessmentParticipantModel
    first = aliased(AssessmentParticipantModel)
    cutoff = run_common._now() - timedelta(hours=ASSESSMENT_JOURNEY_TTL_HOURS)
    # The review queue can still need repair after the closure and audit commit.
    open_review = exists(select(ReviewQueueModel.session_id).where(
        ReviewQueueModel.tenant_id == participant.organization_id,
        ReviewQueueModel.session_id == participant.session_id,
        ReviewQueueModel.status == "open",
    ))
    journey_due = or_(
        and_(
            participant.source_session_id.is_(None), participant.session_id.is_not(None),
            or_(participant.launched_at <= cutoff, participant.launched_at.is_(None)),
        ),
        and_(
            participant.source_session_id.is_not(None),
            or_(first.id.is_(None), first.launched_at <= cutoff, first.launched_at.is_(None)),
        ),
    )
    with get_session_for_current_tenant() as db:
        participants = [
            _participant_payload_from_row(row)
            for row in db.scalars(select(participant).outerjoin(first, and_(
                first.organization_id == participant.organization_id,
                first.run_id == participant.run_id,
                first.session_id == participant.source_session_id,
                first.source_session_id.is_(None),
            )).outerjoin(SessionModel, and_(
                SessionModel.tenant_id == participant.organization_id,
                SessionModel.id == participant.session_id,
            )).where(
                participant.organization_id == principal.tenant_id,
                participant.is_preview.is_(False),
                participant.run_id.is_not(None),
                or_(
                    and_(
                        participant.revoked_at.is_(None), journey_due,
                        or_(
                            participant.session_id.is_(None), SessionModel.id.is_(None),
                            SessionModel.status.in_([*CANDIDATE_MUTABLE_SESSION_STATUSES, "void"]),
                        ),
                    ),
                    and_(
                        participant.revoked_at.is_not(None),
                        participant.revoked_by_user_id == ASSESSMENT_AUTOREVOKE_ACTOR_ID,
                        participant.revoke_reason == ASSESSMENT_AUTOREVOKE_REASON,
                        or_(~revoke_audit_exists(participant), open_review, and_(
                            participant.session_id.is_not(None),
                            or_(SessionModel.status != "void", SessionModel.id.is_(None)),
                        )),
                    ),
                ),
            ).order_by(participant.id))
        ]
    count = failures = 0
    for payload in participants:
        try:
            if dry_run:
                if not payload.get("revoked_at"):
                    if not assessment_participant_expired(payload, include_void=True):
                        continue
                    if payload.get("session_id"):
                        from app.repositories.runtime import session_repository
                        from app.repositories.session_clock import timebox_started

                        session = session_repository.get_session(UUID(payload["session_id"]))
                        if session is not None and session.status in CANDIDATE_MUTABLE_SESSION_STATUSES:
                            # Passing events makes timebox evaluation read-only, including
                            # a deferred tour clock that has not yet persisted its anchor.
                            events = session_repository.list_events(session.id)
                            if timebox_started(session, events=events):
                                continue
                count += 1
                continue
            _, changed = revoke_assessment_participant(
                tenant_id=principal.tenant_id,
                run_id=UUID(payload["run_id"]),
                participant_id=UUID(payload["id"]),
                revoked_by_user_id=ASSESSMENT_AUTOREVOKE_ACTOR_ID,
                reason=ASSESSMENT_AUTOREVOKE_REASON,
                only_if_expired=True,
            )
            count += int(changed)
        except Exception as exc:
            failures += 1
            logger.error(
                "assessment_autorevoke_participant_failed participant_id=%s error_class=%s",
                payload["id"], type(exc).__name__,
            )
    if failures:
        raise AssessmentAutorevokeError(failures)
    return count


def _organization_ids() -> list[str]:
    # Only GLOBAL_SHARED organization IDs cross the discovery boundary.
    with with_principal(None), SessionLocal() as db:
        return list(db.scalars(select(OrganizationModel.id).order_by(OrganizationModel.id)))


def sweep_expired_assessment_participants(*, dry_run: bool = False) -> int:
    count = failures = 0
    for tenant_id in _organization_ids():
        try:
            with with_principal(worker_principal_for_tenant(tenant_id)):
                count += autorevoke_current_tenant(dry_run=dry_run)
        except Exception as exc:
            failures += exc.failures if isinstance(exc, AssessmentAutorevokeError) else 1
            logger.error(
                "assessment_autorevoke_tenant_failed tenant_id=%s error_class=%s",
                tenant_id, type(exc).__name__,
            )
    if failures:
        raise AssessmentAutorevokeError(failures)
    return count


def enqueue_assessment_autorevoke_jobs(*, now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    hour = now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    count = failures = 0
    for tenant_id in _organization_ids():
        key = f"assessment-autorevoke:{tenant_id}:{hour.isoformat()}"
        # The primary key provides atomic deduplication across worker processes,
        # retries, and restarts. The generic idempotency cache is not a lock.
        job_id = str(uuid5(NAMESPACE_URL, key))
        try:
            with with_principal(worker_principal_for_tenant(tenant_id)), get_session_for_current_tenant() as db:
                if db.get(JobRunModel, job_id) is not None:
                    continue
                db.add(JobRunModel(
                    id=job_id, tenant_id=tenant_id, created_by=ASSESSMENT_AUTOREVOKE_ACTOR_ID,
                    job_type=ASSESSMENT_AUTOREVOKE_JOB_TYPE, target_type="assessment_autorevoke", target_id=job_id,
                    status="pending", request_payload={}, attempt_count=0,
                    max_attempts=get_settings().worker_max_attempts_default,
                    idempotency_scope=f"{tenant_id}:{ASSESSMENT_AUTOREVOKE_JOB_TYPE}", idempotency_key=key,
                    created_at=now, updated_at=now, next_attempt_at=now,
                ))
                try:
                    db.commit()
                except IntegrityError:
                    db.rollback()
                    if db.get(JobRunModel, job_id) is None:
                        raise
                else:
                    count += 1
        except Exception as exc:
            failures += 1
            logger.error(
                "assessment_autorevoke_enqueue_failed tenant_id=%s error_class=%s",
                tenant_id, type(exc).__name__,
            )
    if failures:
        raise RuntimeError(f"assessment_autorevoke_enqueue_failures:{failures}")
    return count
