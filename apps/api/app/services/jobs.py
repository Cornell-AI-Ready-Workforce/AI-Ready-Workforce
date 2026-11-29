from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from math import ceil
from threading import Event, Thread
from time import monotonic, sleep
from typing import Any, Callable
from uuid import UUID, uuid4

from psycopg.errors import QueryCanceled
from sqlalchemy import Integer, and_, case, cast, exists, func, literal, select, update
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeoutError
from sqlalchemy.orm import aliased

from app.providers.llm_call_context import JobRuntimeExceeded, current_job_ownership_lost, current_job_deadline
from app.core.config import get_settings
from app.core.database_errors import is_transient_database_error
from app.core.request_context import get_request_id
from app.core.telemetry import operation, record_queue_wait
from app.core.security import UserContext
from app.db.router import get_session_for_current_tenant, get_session_for_tenant
from app.models.jobs import JobAttemptModel, JobAttemptStatus, JobRunModel, JobRunStatus
from app.schemas.audit import (
    AuditLog,
)
from app.schemas.score_protocols import ScoringProtocolRetiredError
from app.schemas.jobs import (
    CandidateJobStatus,
    JobAccepted,
    JobResultResponse,
    JobStatus,
)
from app.services.idempotency import get_cached, set_cached
from app.services.job_claim import claim_job
from app.services.job_idempotency import insert_job_once
from app.services.job_lifecycle import ERROR_CODE_LEASE_EXPIRED, interrupt_lost_attempts, return_job_to_pending
from app.services.job_catalog import build_job_catalog, build_scope_error_classifiers
from app.services.job_types import JobFailureDiagnostics, JobType
from app.services.job_errors import (
    _log_job_event,
    job_error_detail,
    stored_job_error_detail,
)
from app.providers.registry import get_evaluator_provider  # noqa: F401 — late provider patch seam
from app.repositories.runtime import (
    governance_repository,
)

logger = logging.getLogger("aiw.jobs")

_COMPLETION_WRITE_RETRY_DELAYS = (1.0, 2.0, 4.0)

ERROR_CODE_TIMEOUT = "timeout"
ERROR_CODE_DATABASE_TIMEOUT = "database_timeout"
ERROR_CODE_RETRY_EXHAUSTED = "retry_exhausted"
ERROR_CODE_POLICY_BLOCKED = "policy_blocked"
ERROR_CODE_PROVIDER_ERROR = "provider_error"
ERROR_CODE_VALIDATION = "validation_error"
ERROR_CODE_DEPENDENCY = "dependency_unavailable"
ERROR_CODE_INTERNAL = "internal_error"
ERROR_CODE_EVALUATOR_SCHEMA_INVALID = "evaluator_schema_invalid"
ERROR_CODE_EMAIL_CONFIG = "email_config"
ERROR_CODE_EMAIL_IDEMPOTENCY_CONFLICT = "email_idempotency_conflict"
ERROR_CODE_EMAIL_PERMANENT = "email_permanent"
ERROR_CODE_EMAIL_RETRYABLE = "email_retryable"
PERMANENT_ERROR_CODES = {
    "research_export_sensitive_data",
    ERROR_CODE_RETRY_EXHAUSTED,
    ERROR_CODE_EMAIL_CONFIG,
    ERROR_CODE_EMAIL_IDEMPOTENCY_CONFLICT,
    ERROR_CODE_EMAIL_PERMANENT,
    ERROR_CODE_EVALUATOR_SCHEMA_INVALID,
    "scoring_evidence_overflow",
    ERROR_CODE_POLICY_BLOCKED,
    ERROR_CODE_VALIDATION,
}


class JobNotFailedPermanentError(RuntimeError):
    pass


class _JobRetryExhaustedError(RuntimeError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _pipeline_for(job_type: str | None) -> list[str]:
    spec = JOB_TYPES.get(job_type or "")
    return list(spec.steps if spec else JobType.steps)


def _current_step(status: str, job_type: str | None) -> str:
    steps = _pipeline_for(job_type)
    if status == JobRunStatus.PENDING:
        return steps[0]
    if status == JobRunStatus.RUNNING:
        return steps[1] if len(steps) > 1 else steps[0]
    if status == JobRunStatus.RETRYING:
        return "retry_wait"
    if status == JobRunStatus.FAILED_PERMANENT:
        return steps[1] if len(steps) > 1 else steps[0]
    return steps[-1]


def _status_progress(status: str, job_type: str | None = None) -> int:
    spec = JOB_TYPES.get(job_type or "")
    if status == JobRunStatus.COMPLETED:
        return 100
    if status == JobRunStatus.RUNNING:
        return (spec.progress if spec else JobType.progress)[0]
    if status == JobRunStatus.FAILED_PERMANENT:
        return 100
    if status == JobRunStatus.RETRYING:
        return (spec.progress if spec else JobType.progress)[1]
    return 0


def _job_request_id(row: JobRunModel) -> str | None:
    request_payload = (
        row.request_payload
        if isinstance(row.request_payload, dict)
        else {}
    )
    raw_request_id = request_payload.get("request_id")
    return (
        raw_request_id
        if isinstance(raw_request_id, str) and raw_request_id
        else None
    )


def _score_job_stage(row: JobRunModel) -> str | None:
    return score_job_stage(job_type=row.job_type, status=row.status, result_payload=row.result_payload)


def score_job_stage(*, job_type: str | None, status: str | None, result_payload: Any) -> str | None:
    """Candidate-visible stage of a score job: the job's reported stage while
    running, ``evaluating`` before it starts, None once it is terminal."""
    spec = JOB_TYPES.get(job_type or "")
    if spec is None or not spec.candidate_stages or status in {JobRunStatus.COMPLETED, JobRunStatus.FAILED_PERMANENT}:
        return None
    if status in {JobRunStatus.PENDING, JobRunStatus.RETRYING}:
        return spec.candidate_stages[0]
    payload = result_payload if isinstance(result_payload, dict) else {}
    stage = payload.get("stage")
    if isinstance(stage, str) and stage in spec.candidate_stages:
        return stage
    if status == JobRunStatus.RUNNING:
        return spec.candidate_stages[0]
    return None


def _job_status_from_row(row: JobRunModel) -> JobStatus:
    request_id = _job_request_id(row)
    error_detail = stored_job_error_detail(row.error_detail)
    spec = JOB_TYPES.get(row.job_type)
    if spec and spec.error_detail_filter:
        error_detail = spec.error_detail_filter(
            error_detail,
            error_code=row.error_code,
            terminal=row.status == JobRunStatus.FAILED_PERMANENT,
        )
    return JobStatus(
        job_id=UUID(row.id),
        status=row.status,
        stage=_score_job_stage(row),
        job_type=row.job_type,
        target_type=row.target_type,
        target_id=row.target_id,
        progress=_status_progress(row.status, row.job_type),
        current_step=_current_step(row.status, row.job_type),
        error_code=row.error_code,
        error_detail=error_detail,
        submitted_at=row.created_at,
        started_at=row.started_at,
        completed_at=row.completed_at,
        next_attempt_at=row.next_attempt_at,
        lease_owner=row.lease_owner,
        lease_expires_at=row.lease_expires_at,
        attempt_count=row.attempt_count,
        max_attempts=row.max_attempts,
        last_error_code=row.error_code,
        last_error_detail=error_detail,
        failed_step=(
            _failed_step_for(row.job_type, row.error_code, row.error_detail or "")
            if row.error_code
            else None
        ),
        request_id=request_id,
    )


def _classify_error(exc: Exception) -> str:
    if isinstance(exc, PermissionError) and str(exc) == "research_export_sensitive_data":
        return "research_export_sensitive_data"
    if isinstance(exc, JobRuntimeExceeded):
        return "job_runtime_exceeded"
    if isinstance(exc, _JobRetryExhaustedError):
        return ERROR_CODE_RETRY_EXHAUSTED
    if isinstance(exc, (QueryCanceled, OperationalError, PoolTimeoutError)):
        return ERROR_CODE_DATABASE_TIMEOUT
    if isinstance(exc, ScoringProtocolRetiredError):
        return ERROR_CODE_VALIDATION
    for classify in SCOPE_ERROR_CLASSIFIERS:
        error_code = classify(exc)
        if error_code is not None:
            return error_code
    if isinstance(exc, TimeoutError):
        return ERROR_CODE_TIMEOUT
    if isinstance(exc, PermissionError):
        return ERROR_CODE_POLICY_BLOCKED
    if isinstance(exc, ValueError):
        return ERROR_CODE_VALIDATION

    message = str(exc).lower()
    if "not_found" in message or "not_submitted" in message or "unsupported_job_type" in message:
        return ERROR_CODE_VALIDATION
    if "gemini_" in message or "openai_" in message or "provider_" in message:
        return ERROR_CODE_PROVIDER_ERROR
    if "service unavailable" in message or "connection" in message or "dependency" in message:
        return ERROR_CODE_DEPENDENCY
    return ERROR_CODE_INTERNAL


def _is_permanent_job_error(
    job_type: str | None,
    error_code: str,
    error_detail: str,
    *,
    request_payload: dict[str, Any] | None = None,
) -> bool:
    spec = JOB_TYPES.get(job_type or "")
    if spec and spec.permanent_error:
        permanent = spec.permanent_error(error_code, error_detail, request_payload)
        if permanent is not None:
            return permanent
    if error_code == ERROR_CODE_EVALUATOR_SCHEMA_INVALID and "budget_exceeded" in error_detail:
        return False
    return error_code in PERMANENT_ERROR_CODES


def _failed_step_for(
    job_type: str | None,
    error_code: str,
    error_detail: str = "",
) -> str:
    steps = _pipeline_for(job_type)
    spec = JOB_TYPES.get(job_type or "")
    if spec and spec.failed_step:
        failed_step = spec.failed_step(error_code, error_detail)
        if failed_step is not None:
            return failed_step
    if error_code == ERROR_CODE_VALIDATION:
        return steps[0]
    return steps[1] if len(steps) > 1 else steps[0]


def submit_job(
    *,
    job_type: str,
    target_type: str,
    target_id: UUID,
    user: UserContext,
    request_payload: dict[str, Any],
    idempotency_key: str,
) -> JobAccepted:
    cache_scope = f"{user.tenant_id}:{job_type}"
    cached = get_cached(cache_scope, idempotency_key)
    if cached is not None:
        return JobAccepted.model_validate(cached)

    now = _now()
    job_id = uuid4()
    max_attempts = get_settings().worker_max_attempts_default

    request_id = get_request_id()
    normalized_payload = dict(request_payload)
    if request_id:
        normalized_payload.setdefault("request_id", request_id)

    with get_session_for_tenant(user.tenant_id) as db:
        existing = insert_job_once(
            db,
            id=str(job_id),
            tenant_id=user.tenant_id,
            created_by=user.user_id,
            job_type=job_type,
            target_type=target_type,
            target_id=str(target_id),
            status=JobRunStatus.PENDING,
            request_payload=normalized_payload,
            result_payload=None,
            attempt_count=0,
            max_attempts=max_attempts,
            idempotency_scope=cache_scope,
            idempotency_key=idempotency_key,
            created_at=now,
            updated_at=now,
            next_attempt_at=now,
        )
        db.commit()
    if existing is not None:
        # A concurrent submission holds the key: return the receipt it caches.
        return JobAccepted(job_id=UUID(existing.id), status=JobRunStatus.PENDING, submitted_at=existing.created_at)

    accepted = JobAccepted(job_id=job_id, status=JobRunStatus.PENDING, submitted_at=now)
    set_cached(cache_scope, idempotency_key, accepted.model_dump(mode="json"))
    _log_job_event(
        event="job_submitted",
        job_id=str(job_id),
        tenant_id=user.tenant_id,
        job_type=job_type,
        status=JobRunStatus.PENDING,
        attempt_count=0,
        max_attempts=max_attempts,
    )
    return accepted


def get_job_status(
    job_id: UUID,
    tenant_id: str,
    *,
    include_sensitive_generation_output: bool = True,
) -> JobStatus | None:
    with get_session_for_tenant(tenant_id) as db:
        row = db.get(JobRunModel, str(job_id))
        if row is None or row.tenant_id != tenant_id:
            return None
        status = _job_status_from_row(row)
        spec = JOB_TYPES.get(row.job_type)
        if spec and spec.candidate_result_filter and not include_sensitive_generation_output:
            status = status.model_copy(
                update={"error_detail": None, "last_error_detail": None}
            )
        return status


def candidate_job_status(job: JobStatus) -> CandidateJobStatus:
    return CandidateJobStatus(
        job_id=job.job_id,
        status=job.status,
        stage=job.stage,
        progress=job.progress,
        current_step=job.current_step,
        error_code=job.error_code,
    )


def get_jobs_for_tenant(
    tenant_id: str,
    *,
    status: str | None = None,
    job_type: str | None = None,
    limit: int = 100,
) -> list[JobStatus]:
    with get_session_for_tenant(tenant_id) as db:
        query = select(JobRunModel).where(JobRunModel.tenant_id == tenant_id)
        if status is not None:
            query = query.where(JobRunModel.status == status)
        if job_type is not None:
            query = query.where(JobRunModel.job_type == job_type)
        rows = db.execute(query.order_by(JobRunModel.created_at.desc()).limit(limit)).scalars().all()

    return [_job_status_from_row(row) for row in rows]


def get_latest_job_for_target(
    tenant_id: str,
    *,
    target_type: str,
    target_id: str,
    job_type: str | None = None,
) -> JobStatus | None:
    """Return the most-recently-created job for a (target_type, target_id),
    optionally filtered by job_type.

    Lets a caller resolve a target's job state without the job id — the
    candidate debrief uses it to recover a session's scoring job when the
    score_job_id query param was dropped (re-open, bookmark, refresh), so a
    permanently-failed scoring run surfaces its failure instead of polling
    'in progress' forever.
    """
    with get_session_for_tenant(tenant_id) as db:
        query = (
            select(JobRunModel)
            .where(JobRunModel.tenant_id == tenant_id)
            .where(JobRunModel.target_type == target_type)
            .where(JobRunModel.target_id == target_id)
        )
        if job_type is not None:
            query = query.where(JobRunModel.job_type == job_type)
        row = (
            db.execute(
                query.order_by(JobRunModel.created_at.desc(), JobRunModel.id.desc()).limit(1)
            )
            .scalars()
            .first()
        )
        return _job_status_from_row(row) if row is not None else None


def get_stale_leases_for_tenant(tenant_id: str, *, limit: int = 100) -> list[JobStatus]:
    now = _now()
    with get_session_for_tenant(tenant_id) as db:
        rows = (
            db.execute(
                select(JobRunModel)
                .where(JobRunModel.tenant_id == tenant_id)
                .where(JobRunModel.status == literal(JobRunStatus.RUNNING, literal_execute=True))
                .where(JobRunModel.lease_expires_at.is_not(None))
                .where(JobRunModel.lease_expires_at < now)
                .order_by(JobRunModel.lease_expires_at.asc())
                .limit(limit)
            )
            .scalars()
            .all()
        )
    return [_job_status_from_row(row) for row in rows]


QUEUE_FAILURE_RECENT_WINDOW_SECONDS = 2 * 60 * 60
QUEUE_COMPLETION_RECENT_WINDOW_SECONDS = 2 * 60 * 60
QUEUE_COMPLETION_P95_TARGET_SECONDS = 120


def get_queue_runtime_metrics(tenant_id: str) -> dict[str, int]:
    now = _now()
    failure_cutoff = now - timedelta(seconds=QUEUE_FAILURE_RECENT_WINDOW_SECONDS)
    completion_cutoff = now - timedelta(
        seconds=QUEUE_COMPLETION_RECENT_WINDOW_SECONDS
    )
    terminal_at = func.coalesce(
        JobRunModel.completed_at,
        JobRunModel.updated_at,
        JobRunModel.created_at,
    )
    pending_clause = and_(
        JobRunModel.status.in_((JobRunStatus.PENDING, JobRunStatus.RETRYING)),
        JobRunModel.job_type.in_(SUPPORTED_JOB_TYPES),
    )
    recent_failure_clause = and_(
        JobRunModel.status == JobRunStatus.FAILED_PERMANENT,
        terminal_at >= failure_cutoff,
    )
    recent_completion_clause = and_(
        JobRunModel.status == JobRunStatus.COMPLETED,
        terminal_at >= completion_cutoff,
    )

    later_success = aliased(JobRunModel)
    later_success_terminal_at = func.coalesce(
        later_success.completed_at,
        later_success.updated_at,
        later_success.created_at,
    )
    unrecovered_failure_clause = and_(
        recent_failure_clause,
        ~exists(
            select(1)
            .select_from(later_success)
            .where(later_success.tenant_id == JobRunModel.tenant_id)
            .where(later_success.job_type == JobRunModel.job_type)
            .where(later_success.status == JobRunStatus.COMPLETED)
            .where(later_success_terminal_at >= terminal_at)
        ),
    )

    with get_session_for_tenant(tenant_id) as db:
        aggregate = db.execute(
            select(
                func.count().filter(pending_clause).label("backlog_count"),
                func.min(
                    case((pending_clause, func.coalesce(JobRunModel.next_attempt_at, JobRunModel.created_at)), else_=None)
                ).label("oldest_pending_at"),
                func.count()
                .filter(JobRunModel.status == JobRunStatus.RETRYING)
                .label("retrying_count"),
                func.count()
                .filter(JobRunModel.status == JobRunStatus.FAILED_PERMANENT)
                .label("failed_permanent_count"),
                func.count()
                .filter(recent_failure_clause)
                .label("recent_failure_count"),
                func.count()
                .filter(unrecovered_failure_clause)
                .label("unrecovered_failure_count"),
                func.count()
                .filter(
                    and_(
                        JobRunModel.status == JobRunStatus.RUNNING,
                        JobRunModel.lease_owner.is_not(None),
                    )
                )
                .label("inflight_count"),
                func.count()
                .filter(recent_completion_clause)
                .label("recent_completion_count"),
            ).where(JobRunModel.tenant_id == tenant_id)
        ).one()

        recent_completion_count = int(aggregate.recent_completion_count or 0)
        recent_completion_p95_seconds = 0
        if recent_completion_count:
            if db.bind is not None and db.bind.dialect.name == "sqlite":
                raw_duration = func.round(
                    (
                        func.julianday(terminal_at)
                        - func.julianday(JobRunModel.created_at)
                    )
                    * 86400
                )
            else:
                raw_duration = func.extract(
                    "epoch", terminal_at - JobRunModel.created_at
                )
            duration_seconds = cast(
                case((raw_duration > 0, raw_duration), else_=0),
                Integer,
            )
            rank_offset = max(0, ceil(0.95 * recent_completion_count) - 1)
            recent_completion_p95_seconds = int(
                db.execute(
                    select(duration_seconds)
                    .where(JobRunModel.tenant_id == tenant_id)
                    .where(recent_completion_clause)
                    .order_by(duration_seconds.asc())
                    .offset(rank_offset)
                    .limit(1)
                ).scalar_one()
            )

    oldest_pending_age_seconds = 0
    if aggregate.oldest_pending_at is not None:
        oldest_pending_age_seconds = max(
            0,
            int((now - _as_utc(aggregate.oldest_pending_at)).total_seconds()),
        )

    return {
        "queue_backlog_count": int(aggregate.backlog_count or 0),
        "queue_oldest_pending_age_seconds": oldest_pending_age_seconds,
        "queue_retrying_count": int(aggregate.retrying_count or 0),
        "queue_failed_permanent_count": int(aggregate.failed_permanent_count or 0),
        "queue_failed_permanent_recent_count": int(aggregate.recent_failure_count or 0),
        "queue_failed_permanent_unrecovered_recent_count": int(
            aggregate.unrecovered_failure_count or 0
        ),
        "queue_failed_permanent_recent_window_seconds": QUEUE_FAILURE_RECENT_WINDOW_SECONDS,
        "queue_inflight_leased_count": int(aggregate.inflight_count or 0),
        "queue_completed_recent_count": recent_completion_count,
        "queue_completed_recent_p95_seconds": recent_completion_p95_seconds,
        "queue_completed_recent_window_seconds": QUEUE_COMPLETION_RECENT_WINDOW_SECONDS,
        "queue_completion_p95_target_seconds": QUEUE_COMPLETION_P95_TARGET_SECONDS,
    }


def _with_job_operational_metadata(row: JobRunModel, result_payload: dict[str, Any]) -> dict[str, Any]:
    spec = JOB_TYPES.get(row.job_type)
    if spec and spec.operational_result:
        return spec.operational_result(row, result_payload)
    return result_payload


def get_job_result(
    job_id: UUID,
    tenant_id: str,
    *,
    include_operational_metadata: bool = False,
    include_sensitive_generation_output: bool = True,
) -> JobResultResponse | None:
    with get_session_for_tenant(tenant_id) as db:
        row = db.get(JobRunModel, str(job_id))
        if row is None or row.tenant_id != tenant_id:
            return None
        spec = JOB_TYPES.get(row.job_type)
        if row.result_payload is None or row.status in {JobRunStatus.PENDING, JobRunStatus.RUNNING, JobRunStatus.RETRYING}:
            result_payload: dict[str, Any]
            if row.status in {JobRunStatus.PENDING, JobRunStatus.RUNNING, JobRunStatus.RETRYING}:
                result_payload = {
                    "error_code": "job_not_ready",
                    "error_detail": "Job result not available yet",
                    "last_error_code": row.error_code,
                    "last_error_detail": stored_job_error_detail(row.error_detail),
                    "current_step": _current_step(row.status, row.job_type),
                }
            elif row.error_code or row.error_detail:
                result_payload = {
                    "error_code": row.error_code,
                    "error_detail": stored_job_error_detail(row.error_detail),
                    "failed_step": _failed_step_for(
                        row.job_type,
                        row.error_code or ERROR_CODE_INTERNAL,
                        row.error_detail or "",
                    ),
                }
            else:
                result_payload = {}
            if spec and spec.operator_result_filter:
                result_payload = spec.operator_result_filter(
                    result_payload,
                    terminal=row.status == JobRunStatus.FAILED_PERMANENT,
                )
            if spec and spec.candidate_result_filter and not include_sensitive_generation_output:
                result_payload = spec.candidate_result_filter(row, result_payload)
            return JobResultResponse(
                job_id=UUID(row.id),
                status=row.status,
                result=result_payload,
                request_id=_job_request_id(row),
            )
        result_payload = dict(row.result_payload)
        for field in ("error_detail", "last_error_detail"):
            if result_payload.get(field) is not None:
                result_payload[field] = stored_job_error_detail(result_payload[field])
        if spec and spec.operator_result_filter:
            result_payload = spec.operator_result_filter(
                result_payload,
                terminal=row.status == JobRunStatus.FAILED_PERMANENT,
            )
        if spec and spec.candidate_result_filter and not include_sensitive_generation_output:
            result_payload = spec.candidate_result_filter(row, result_payload)
        if include_operational_metadata:
            result_payload = _with_job_operational_metadata(row, result_payload)
        return JobResultResponse(
            job_id=UUID(row.id),
            status=row.status,
            result=result_payload,
            request_id=_job_request_id(row),
        )


def _audit_system(tenant_id: str, action: str, resource_type: str, resource_id: str, metadata: dict[str, Any] | None = None):
    entry = AuditLog(
        tenant_id=tenant_id,
        actor_role="system",
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        metadata=metadata or {},
    )
    governance_repository.append_audit_log(entry.model_dump(mode="json"))


JOB_TYPES = build_job_catalog()
SCOPE_ERROR_CLASSIFIERS = build_scope_error_classifiers()
SUPPORTED_JOB_TYPES = frozenset(JOB_TYPES)


def _execute_job(job: JobRunModel) -> dict[str, Any]:
    spec = JOB_TYPES.get(job.job_type)
    if spec is None:
        raise RuntimeError("unsupported_job_type")
    return spec.run(job)


def _execute_job_with_principal(
    job: JobRunModel,
    *,
    executor: Callable[[JobRunModel], dict[str, Any]] = _execute_job,
) -> dict[str, Any]:
    """Run ``executor(job)`` with PrincipalContext set to the job's tenant.

    Phase 2A.1 step 4. Workers run outside the FastAPI request context, so
    the auth middleware never fires for them. This wrapper populates the
    PrincipalContext ContextVar with ``actor_type="worker"`` and the
    job's tenant_id before dispatch, and resets it on completion or
    exception. Without this, every TENANT_OWNED query inside a job
    handler would fail closed under RLS.

    The ``executor`` parameter is a seam for tests; production paths use
    the default ``_execute_job`` dispatcher.
    """
    from app.core.principal_context import PrincipalContext, with_principal

    principal = PrincipalContext(
        tenant_id=job.tenant_id,
        user_id=job.created_by or "worker",
        actor_type="worker",
        roles=("worker",),
    )
    with with_principal(principal), operation("job.execute", trace_parent=job.trace_parent, job_type=job.job_type):
        return executor(job)


def _claim_next_job(
    *, worker_id: str, now: datetime, interactive_only: bool = False,
) -> tuple[str, str, str] | None:
    lease_expires_at = now + timedelta(seconds=float(get_settings().worker_lease_seconds))
    with get_session_for_current_tenant() as db:
        claimed = claim_job(
            db, worker_id=worker_id, now=now, lease_expires_at=lease_expires_at,
            supported_job_types=SUPPORTED_JOB_TYPES, interactive_only=interactive_only,
        )
        if claimed is None:
            return None
        candidate, attempt_id = claimed
        next_attempt_no = int(candidate.attempt_count) + 1
        ready_at = candidate.created_at
        if candidate.status == JobRunStatus.PENDING:
            ready_at = candidate.next_attempt_at or candidate.created_at
        elif candidate.status == JobRunStatus.RETRYING:
            ready_at = candidate.next_attempt_at
        elif candidate.status == JobRunStatus.RUNNING:
            ready_at = candidate.lease_expires_at
        record_queue_wait(
            ready_at=ready_at, claimed_at=now, job_type=candidate.job_type,
            trace_parent=candidate.trace_parent,
        )
        _log_job_event(
            event="job_claimed",
            job_id=str(candidate.id),
            tenant_id=str(candidate.tenant_id),
            job_type=str(candidate.job_type),
            status=JobRunStatus.RUNNING,
            attempt_count=next_attempt_no,
        )
        return str(candidate.tenant_id), str(candidate.id), attempt_id


def _worker_still_owns_job(db, *, job_id: str, worker_id: str, claimed_attempt: int) -> bool:
    """Lock the job and fence terminal writes on status, owner and attempt (WS10 A3 finding 3).

    One locking statement checks all three on the latest row version. Reclaims,
    releases and other terminal writes fail it, so stale workers overwrite nothing.
    """
    return db.execute(
        select(JobRunModel.id)
        .where(JobRunModel.id == job_id)
        .where(JobRunModel.status == JobRunStatus.RUNNING)
        .where(JobRunModel.lease_owner == worker_id)
        .where(JobRunModel.attempt_count == claimed_attempt)
        .with_for_update()
    ).first() is not None


class _JobLeaseHeartbeat:
    def __init__(
        self,
        *,
        tenant_id: str,
        job_id: str,
        job_type: str,
        worker_id: str,
        claimed_attempt: int,
        lease_seconds: float,
        clock: Callable[[], datetime],
        interval_seconds: float | None = None,
    ) -> None:
        if lease_seconds <= 0:
            raise ValueError("worker_lease_seconds_must_be_positive")
        interval = lease_seconds / 3.0 if interval_seconds is None else interval_seconds
        if interval <= 0:
            raise ValueError("heartbeat_interval_seconds_must_be_positive")
        self.tenant_id = tenant_id
        self.job_id = job_id
        self.job_type = job_type
        self.worker_id = worker_id
        self.claimed_attempt = claimed_attempt
        self.lease_seconds = lease_seconds
        self.interval_seconds = interval
        self._deadline = monotonic() + float(get_settings().worker_job_max_runtime_seconds)
        self._clock = clock
        self._stop = Event()
        self.ownership_lost = Event()
        self.runtime_exceeded = Event()
        self._thread = Thread(
            target=self._run,
            name=f"job-lease-heartbeat-{job_id}-{claimed_attempt}",
            daemon=True,
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join()

    def _run(self) -> None:
        from app.core.principal_context import with_principal
        from app.services.job_dispatch import worker_principal_for_tenant

        with with_principal(worker_principal_for_tenant(self.tenant_id)):
            while not self._stop.wait(min(self.interval_seconds, max(0.0, self._deadline - monotonic()))):
                if monotonic() >= self._deadline:
                    self.runtime_exceeded.set()
                    _log_job_event(
                        event="job_runtime_exceeded",
                        job_id=self.job_id,
                        tenant_id=self.tenant_id,
                        job_type=self.job_type,
                        status="runtime_exceeded",
                        attempt_count=self.claimed_attempt,
                    )
                    return
                try:
                    still_owned = self._renew_once()
                except Exception as exc:
                    _log_job_event(
                        event="job_lease_renewal_failed",
                        job_id=self.job_id,
                        tenant_id=self.tenant_id,
                        job_type=self.job_type,
                        status="heartbeat_failed",
                        attempt_count=self.claimed_attempt,
                        error_detail=job_error_detail(exc),
                    )
                    continue
                if still_owned:
                    continue
                self.ownership_lost.set()
                _log_job_event(
                    event="job_lease_renewal_lost",
                    job_id=self.job_id,
                    tenant_id=self.tenant_id,
                    job_type=self.job_type,
                    status="superseded",
                    attempt_count=self.claimed_attempt,
                )
                return

    def _renew_once(self) -> bool:
        lease_expires_at = self._clock() + timedelta(seconds=self.lease_seconds)
        with get_session_for_tenant(self.tenant_id) as db:
            renewed = db.execute(
                update(JobRunModel)
                .where(JobRunModel.id == self.job_id)
                .where(JobRunModel.tenant_id == self.tenant_id)
                .where(JobRunModel.status == JobRunStatus.RUNNING)
                .where(JobRunModel.attempt_count == self.claimed_attempt)
                .where(JobRunModel.lease_owner == self.worker_id)
                .values(lease_expires_at=lease_expires_at)
            )
            if renewed.rowcount != 1:
                db.rollback()
                return False
            db.commit()
            return True


def _complete_job(
    db, job: JobRunModel, attempt_id: str, worker_id: str, claimed_attempt: int,
    result: dict[str, Any], started_at: datetime,
) -> None:
    fields: dict[str, Any] = dict(job_id=job.id, tenant_id=job.tenant_id, job_type=job.job_type)
    max_attempts = int(job.max_attempts)
    delays = iter(_COMPLETION_WRITE_RETRY_DELAYS)
    deadline = monotonic() + 30.0
    retrying = False
    while True:
        try:
            job = db.get(JobRunModel, fields["job_id"])
            attempt = db.get(JobAttemptModel, attempt_id)
            assert job is not None and attempt is not None
            spec = JOB_TYPES.get(job.job_type)
            # Only this attempt completes its own attempt row: a completed pair after a failed commit is a lost ack.
            ack_lost = retrying and job.status == JobRunStatus.COMPLETED and attempt.status == JobAttemptStatus.COMPLETED
            if not ack_lost and not _worker_still_owns_job(
                db, job_id=job.id, worker_id=worker_id, claimed_attempt=claimed_attempt,
            ):
                db.rollback()
                if spec and spec.cleanup_uncommitted_result:
                    spec.cleanup_uncommitted_result(fields["tenant_id"], fields["job_id"], result)
                _log_job_event(
                    event="job_write_skipped_superseded", **fields, status="superseded",
                    attempt_count=int(job.attempt_count),
                )
                return
            latency_ms = None
            if not ack_lost:
                if spec and spec.before_success_write:
                    spec.before_success_write(db, job, result)
                completed = _now()
                latency_ms = max(1, int((completed - started_at).total_seconds() * 1000))
                job.status = JobRunStatus.COMPLETED
                attempt.status = JobAttemptStatus.COMPLETED
                job.result_payload = result
                job.error_code = None
                job.error_detail = None
                job.completed_at = job.updated_at = attempt.completed_at = completed
                job.lease_owner = None
                job.lease_expires_at = None
                with operation("job.complete", trace_parent=job.trace_parent, job_type=job.job_type):
                    db.commit()
            _log_job_event(
                event="job_completion_ack_lost" if ack_lost else "job_completed", **fields, status=JobRunStatus.COMPLETED,
                attempt_count=claimed_attempt, max_attempts=max_attempts,
                latency_ms=latency_ms, error_code=ERROR_CODE_DATABASE_TIMEOUT if ack_lost else None,
            )
            return
        except Exception as exc:
            if _classify_error(exc) != ERROR_CODE_DATABASE_TIMEOUT:
                raise
            # Release failed writes and locks before sleeping or reloading rows.
            db.rollback()
            delay = next(delays, None)
            if delay is None or monotonic() + delay > deadline:
                raise
            _log_job_event(
                event="job_completion_write_retry", **fields, status=JobRunStatus.RUNNING,
                attempt_count=claimed_attempt, max_attempts=max_attempts,
                error_code=ERROR_CODE_DATABASE_TIMEOUT,
            )
            sleep(delay)
            retrying = True


def process_jobs_once(
    *,
    worker_id: str = "worker-main",
    heartbeat_interval_seconds: float | None = None,
    before_claim: Callable[[str], bool] | None = None,
    on_database_answered: Callable[[], None] | None = None,
) -> bool:
    """Lease and execute one due job under its tenant principal; False means idle.

    Continuous worker slots share tenant discovery. Discovery errors propagate.
    Retry completion database outages without failing the finished attempt.
    """
    from app.core.principal_context import with_principal
    from app.services.job_dispatch import (
        current_slot_dispatch,
        list_tenants_with_pending_jobs,
        worker_principal_for_tenant,
    )

    dispatch = current_slot_dispatch.get()
    tenants = dispatch.list_tenants() if dispatch is not None else list_tenants_with_pending_jobs()
    interactive_only = dispatch is not None and dispatch.interactive_only
    now = _now()
    claim: tuple[str, str, str] | None = None
    for tenant_id in tenants:
        if before_claim is not None and not before_claim(tenant_id):
            return False
        with with_principal(worker_principal_for_tenant(tenant_id)):
            claim = _claim_next_job(worker_id=worker_id, now=now, interactive_only=interactive_only)
        if claim is not None:
            if on_database_answered is not None:
                on_database_answered()
            break
    if claim is None:
        return False
    tenant_id, job_id, attempt_id = claim

    with with_principal(worker_principal_for_tenant(tenant_id)):
        with get_session_for_tenant(tenant_id) as db:
            job = db.get(JobRunModel, job_id)
            attempt = db.get(JobAttemptModel, attempt_id)
            assert job is not None and attempt is not None
            claimed_attempt = int(attempt.attempt_no)
            heartbeat = _JobLeaseHeartbeat(
                tenant_id=tenant_id,
                job_id=job.id,
                job_type=job.job_type,
                worker_id=worker_id,
                claimed_attempt=claimed_attempt,
                lease_seconds=float(get_settings().worker_lease_seconds),
                clock=_now,
                interval_seconds=heartbeat_interval_seconds,
            )
            # Detach handler input and release the read transaction before slow work.
            # Finalization reloads rows in a fresh transaction.
            db.expunge(job)
            db.expunge(attempt)
            db.rollback()
            heartbeat.start()
            ownership_token = current_job_ownership_lost.set(heartbeat.ownership_lost)
            runtime_token = current_job_deadline.set(heartbeat._deadline)

            result = None
            try:
                try:
                    # One claim past the limit recovers a crash on the last attempt.
                    if claimed_attempt > int(job.max_attempts) + 1:
                        spec = JOB_TYPES.get(job.job_type)
                        if spec and spec.before_retry_exhausted:
                            spec.before_retry_exhausted(job)
                        raise _JobRetryExhaustedError("job_retry_limit_exhausted")
                    result = _execute_job_with_principal(job)
                finally:
                    current_job_deadline.reset(runtime_token)
                    current_job_ownership_lost.reset(ownership_token)
                    heartbeat.stop()
                _complete_job(db, job, attempt_id, worker_id, claimed_attempt, result, now)
                return True
            except Exception as exc:
                db.rollback()
                spec = JOB_TYPES.get(job.job_type)
                if spec and spec.cleanup_uncommitted_result and result is not None:
                    if spec.cleanup_uncommitted_result(tenant_id, job_id, result):
                        _log_job_event(
                            event="job_completion_ack_lost",
                            job_id=job.id,
                            tenant_id=job.tenant_id,
                            job_type=job.job_type,
                            status=JobRunStatus.COMPLETED,
                            attempt_count=int(job.attempt_count),
                            max_attempts=job.max_attempts,
                            error_code=_classify_error(exc),
                        )
                        return True
                # A finished handler must not spend an attempt on a database outage.
                if result is not None and is_transient_database_error(exc):
                    raise
                job = db.get(JobRunModel, job_id)
                attempt = db.get(JobAttemptModel, attempt_id)
                assert job is not None and attempt is not None
                # Classify before the ownership check so the diagnostic survives
                # even when this attempt turns out to be superseded (finding R5-3).
                error_code = _classify_error(exc)
                error_detail = job_error_detail(exc)
                failure_diagnostics = (
                    spec.record_failure_diagnostics(job, exc)
                    if spec and spec.record_failure_diagnostics
                    else JobFailureDiagnostics()
                )
                # Lock SESSION before JOB, matching finalize_score_attempt to avoid
                # deadlocks (finding R5-1). No-op for non-score jobs / SQLite.
                if spec and spec.lock_scope_before_ownership:
                    spec.lock_scope_before_ownership(db, job)
                if not _worker_still_owns_job(
                    db, job_id=job.id, worker_id=worker_id, claimed_attempt=claimed_attempt
                ):
                    db.rollback()
                    # Preserve the stale attempt's failure in the log, without
                    # overwriting the reclaim owner's terminal state.
                    _log_job_event(
                        event="job_write_skipped_superseded",
                        job_id=job.id,
                        tenant_id=job.tenant_id,
                        job_type=job.job_type,
                        status="superseded",
                        attempt_count=int(job.attempt_count),
                        error_code=error_code,
                        error_detail=error_detail,
                        failure_diagnostics=failure_diagnostics,
                    )
                    return True
                completed = _now()
                latency_ms = max(1, int((completed - now).total_seconds() * 1000))

                permanent_error = _is_permanent_job_error(
                    job.job_type,
                    error_code,
                    error_detail,
                    request_payload=job.request_payload,
                )
                retry_max_attempts = int(job.max_attempts)
                if spec and spec.grant_retry_before_failure_write:
                    spec.grant_retry_before_failure_write(job, exc)
                terminal_failure = (
                    permanent_error
                    or int(job.attempt_count) >= int(job.max_attempts)
                )
                if spec and spec.before_failure_write:
                    spec.before_failure_write(job, exc, error_code, error_detail, terminal_failure, failure_diagnostics)
                if terminal_failure:
                    job.status = JobRunStatus.FAILED_PERMANENT
                    job.completed_at = completed
                    job.next_attempt_at = None
                    job.result_payload = {
                        "error_code": error_code,
                        "error_detail": error_detail,
                        "failed_step": _failed_step_for(
                            job.job_type,
                            error_code,
                            error_detail,
                        ),
                    }
                    if spec and spec.after_terminal_fields:
                        spec.after_terminal_fields(db, job, completed)
                else:
                    job.status = JobRunStatus.RETRYING
                    settings = get_settings()
                    retry_base_seconds = float(settings.worker_retry_base_seconds)
                    if error_code == ERROR_CODE_DATABASE_TIMEOUT:
                        retry_base_seconds = max(30.0, retry_base_seconds)
                    retry_budget = (spec.max_attempts if spec and spec.max_attempts is not None
                                    else settings.worker_max_attempts_default)
                    # Requeues and shutdown refunds extend the budget without growing backoff.
                    retry_window_start = max(0, retry_max_attempts - retry_budget)
                    attempts_in_window = max(1, int(job.attempt_count) - retry_window_start)
                    retry_delay_seconds = retry_base_seconds * (
                        2 ** (attempts_in_window - 1)
                    )
                    job.next_attempt_at = completed + timedelta(seconds=retry_delay_seconds)
                    job.result_payload = None

                job.error_code = error_code
                job.error_detail = error_detail
                job.updated_at = completed
                job.lease_owner = None
                job.lease_expires_at = None

                attempt.status = JobAttemptStatus.FAILED
                attempt.error_code = error_code
                attempt.error_detail = error_detail
                attempt.completed_at = completed

                with operation("job.complete", trace_parent=job.trace_parent, job_type=job.job_type):
                    db.commit()
                _log_job_event(
                    event="job_failed_permanent"
                    if job.status == JobRunStatus.FAILED_PERMANENT
                    else "job_retry_scheduled",
                    job_id=job.id,
                    tenant_id=job.tenant_id,
                    job_type=job.job_type,
                    status=job.status,
                    attempt_count=job.attempt_count,
                    max_attempts=job.max_attempts,
                    error_code=error_code,
                    error_detail=(
                        str(exc) if job.job_type == "score" and error_code != ERROR_CODE_DATABASE_TIMEOUT
                        else error_detail
                        if (spec and spec.log_failure_detail) or error_code == ERROR_CODE_DATABASE_TIMEOUT else None
                    ),
                    latency_ms=latency_ms,
                    failure_diagnostics=failure_diagnostics,
                )
                return True


def process_jobs_until_empty(limit: int = 100, *, worker_id: str = "worker-main") -> int:
    processed = 0
    for _ in range(limit):
        if not process_jobs_once(worker_id=worker_id):
            break
        processed += 1
    return processed


def release_worker_jobs(*, tenant_id: str, worker_id: str) -> int:
    """Refund interrupted claims only after the supervisor has stopped the worker."""
    from app.core.principal_context import with_principal
    from app.services.job_dispatch import worker_principal_for_tenant

    with with_principal(worker_principal_for_tenant(tenant_id)), get_session_for_tenant(tenant_id) as db:
        rows = db.scalars(
            select(JobRunModel)
            .where(JobRunModel.tenant_id == tenant_id)
            .where(JobRunModel.lease_owner == worker_id)
            .where(JobRunModel.status == JobRunStatus.RUNNING)
            .with_for_update()
        ).all()
        now = _now()
        released = []
        for job in rows:
            earlier_interruptions = db.scalar(
                select(func.count()).select_from(JobAttemptModel)
                .where(JobAttemptModel.tenant_id == tenant_id)
                .where(JobAttemptModel.job_id == job.id)
                .where(JobAttemptModel.attempt_no < job.attempt_count)
                .where(JobAttemptModel.status == JobAttemptStatus.INTERRUPTED)
                # A reclaim after lease expiry is not a shutdown release and earns no refund.
                .where(JobAttemptModel.error_code.is_distinct_from(ERROR_CODE_LEASE_EXPIRED))
            )
            interrupt_lost_attempts(db, tenant_id=tenant_id, job_id=job.id, below=job.attempt_count, now=now)
            db.execute(
                update(JobAttemptModel)
                .where(JobAttemptModel.tenant_id == tenant_id)
                .where(JobAttemptModel.job_id == job.id)
                .where(JobAttemptModel.status == JobAttemptStatus.RUNNING)
                .values(status=JobAttemptStatus.INTERRUPTED, completed_at=now)
            )
            # Attempt numbers identify append-only score runs and must never repeat.
            max_attempts = job.max_attempts + int(earlier_interruptions < 2)
            if not return_job_to_pending(
                db, JobRunModel.id == job.id, JobRunModel.tenant_id == tenant_id,
                JobRunModel.status == JobRunStatus.RUNNING, JobRunModel.lease_owner == worker_id,
                JobRunModel.attempt_count == job.attempt_count, now=now, max_attempts=max_attempts, started_at=None,
            ):
                raise RuntimeError("job_release_lost_locked_row")
            released.append((job.id, job.job_type, job.attempt_count, max_attempts))
        db.commit()
        for job_id, job_type, attempt_count, max_attempts in released:
            _log_job_event(
                event="job_released_on_shutdown", job_id=job_id, tenant_id=tenant_id,
                job_type=job_type, status=JobRunStatus.PENDING, attempt_count=attempt_count, max_attempts=max_attempts,
            )
        return len(released)
