from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import Interval, and_, literal, literal_column, or_, select, text
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.principal_context import PrincipalContext, get_current_principal, with_principal
from app.db.router import get_session_for_current_tenant
from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel
from app.models.events import EventLogModel
from app.models.jobs import JobRunModel
from app.models.organizations import OrganizationModel
from app.models.sessions import SessionModel
from app.repositories import session_clock
from app.services.job_dispatch import worker_principal_for_tenant
from app.services.session_timebox import freeze_expired_session_if_due

logger = logging.getLogger(__name__)
SESSION_TIMEBOX_SWEEP_JOB_TYPE = "session_timebox_sweep"


def sweep_current_tenant() -> dict[str, int]:
    principal = get_current_principal()
    if not isinstance(principal, PrincipalContext) or principal.actor_type != "worker":
        raise RuntimeError("session_timebox_sweep_requires_worker_principal")
    events = select(EventLogModel.id).where(
        EventLogModel.tenant_id == SessionModel.tenant_id,
        EventLogModel.session_id == SessionModel.id,
    ).correlate(SessionModel)
    started = events.where(EventLogModel.event_type == "session_started", EventLogModel.trust_class == "server_authoritative")
    deferred = events.where(EventLogModel.event_type == "session_timebox_tour_deferred").exists()
    anchored = events.where(EventLogModel.event_type == "session_timebox_started").exists()
    score_job = select(JobRunModel.id).where(
        JobRunModel.tenant_id == SessionModel.tenant_id, JobRunModel.target_id == SessionModel.id,
        JobRunModel.target_type == "session", JobRunModel.job_type == "score",
    )
    with get_session_for_current_tenant() as db:
        session_ids = list(db.scalars(select(SessionModel.id).where(
            SessionModel.tenant_id == principal.tenant_id,
            # Literals keep the partial index usable in generic prepared plans.
            text("(sessions.status = 'active' OR (sessions.status = 'submitted' AND sessions.submit_source IN ('timebox', 'autorevoke') AND sessions.policy ->> 'assessment_mode' = 'assessment'))"),
            or_(text("sessions.status = 'active'"), ~score_job.exists()),
            SessionModel.is_preview.is_(False),
            ~select(AssessmentParticipantModel.id).where(
                AssessmentParticipantModel.organization_id == SessionModel.tenant_id,
                AssessmentParticipantModel.session_id == SessionModel.id,
                AssessmentParticipantModel.is_preview.is_(True),
            ).exists(),
            text("json_typeof(sessions.policy -> 'time_limit_minutes') = 'number' AND (sessions.policy ->> 'time_limit_minutes') ~ '^[1-9][0-9]*$'"),
            started.exists(),
            or_(
                ~deferred, anchored,
                events.where(EventLogModel.event_type == "cowork_tour_terminated").exists(),
                started.where(EventLogModel.occurred_at <= session_clock._now() - timedelta(
                    seconds=session_clock.TIMEBOX_TOUR_HARD_CAP_SECONDS,
                )).exists(),
            ),
            # A due tour needs its anchor even before the earliest possible expiry.
            # A limit of ten digits or more counts as due: SQL cannot hold its date, and one bad row must not stop the tenant.
            or_(text("sessions.status = 'submitted'"), and_(deferred, ~anchored), started.where(
                EventLogModel.occurred_at <= literal(session_clock._now()) - literal_column(
                    "CASE WHEN (sessions.policy ->> 'time_limit_minutes') ~ '^[1-9][0-9]{0,8}$'"
                    " THEN (sessions.policy ->> 'time_limit_minutes')::int ELSE 0 END * interval '1 minute'", Interval),
            ).exists()),
        ).order_by(SessionModel.id)))
    count = failures = 0
    for session_id in session_ids:
        try:
            frozen = freeze_expired_session_if_due(session_id, tenant_id=principal.tenant_id)
            count += int(frozen is not None)
        except Exception:
            failures += 1
            logger.warning(
                "session_timebox_sweep_session_failed session_id=%s", session_id, exc_info=True,
            )
    return {"submitted": count, "failures": failures}


def enqueue_session_timebox_sweep_jobs(*, now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    settings = get_settings()
    interval = settings.session_timebox_sweep_interval_seconds
    # Like autorevoke, discover only GLOBAL_SHARED IDs outside tenant scope.
    with with_principal(None), SessionLocal() as db:
        tenant_ids = list(db.scalars(select(OrganizationModel.id).where(
            OrganizationModel.status == "active",
        ).order_by(OrganizationModel.id)))
    count = failures = 0
    for tenant_id in tenant_ids:
        key = f"session-timebox-sweep:{tenant_id}"
        job_id = str(uuid5(NAMESPACE_URL, key))
        try:
            with with_principal(worker_principal_for_tenant(tenant_id)), get_session_for_current_tenant() as db:
                job = db.get(JobRunModel, job_id, with_for_update=True)
                if job is not None and (
                    job.status not in {"completed", "failed_permanent"}
                    or now < job.created_at + timedelta(seconds=interval)
                ):
                    continue
                if job is not None:
                    # Reuse one row; retain monotonic attempts and grant a fresh retry budget.
                    job.status = "pending"
                    job.created_at = job.updated_at = job.next_attempt_at = now
                    job.started_at = job.completed_at = job.lease_expires_at = None
                    job.lease_owner = job.error_code = job.error_detail = None
                    job.result_payload = None
                    job.max_attempts = job.attempt_count + settings.worker_max_attempts_default
                else:
                    db.add(JobRunModel(
                        id=job_id, tenant_id=tenant_id, created_by="system:session_timebox_sweep",
                        job_type=SESSION_TIMEBOX_SWEEP_JOB_TYPE, target_type="session_timebox_sweep", target_id=job_id,
                        status="pending", request_payload={}, attempt_count=0,
                        max_attempts=settings.worker_max_attempts_default,
                        idempotency_scope=f"{tenant_id}:{SESSION_TIMEBOX_SWEEP_JOB_TYPE}", idempotency_key=key,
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
                "session_timebox_sweep_enqueue_failed tenant_id=%s error_class=%s",
                tenant_id, type(exc).__name__,
            )
    if failures:
        raise RuntimeError(f"session_timebox_sweep_enqueue_failures:{failures}")
    return count
