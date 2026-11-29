from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from app.services.candidate_session_access import require_candidate_session_accessible
from app.api.deps import require_roles
from app.core.security import UserContext
from app.core.request_context import get_request_id
from app.schemas.score_protocols import ScoringProtocolRetiredError
from app.schemas.jobs import (
    CandidateJobStatus,
    JobResultResponse,
    JobStatus,
    JobStatusListResponse,
)
from app.services.jobs import (
    JobNotFailedPermanentError,
    candidate_job_status,
    get_job_result,
    get_job_status,
    get_jobs_for_tenant,
    get_stale_leases_for_tenant,
)
from app.services.job_lifecycle import requeue_permanently_failed_job
from app.services.score_job_lifecycle import ScoringInputUnavailableError
from app.services.retired_jobs import retired_job_result
from app.repositories.runtime import session_repository

router = APIRouter(prefix="/v1/jobs", tags=["jobs"])

STAFF_OPERATIONAL_METADATA_ROLES = {"admin", "hiring_manager", "hiring_specialist"}


def _require_candidate_job_access(
    job: JobStatus,
    user: UserContext,
) -> None:
    if user.role != "candidate":
        return
    if job.job_type == "annotate_segments" or job.target_type != "session" or not job.target_id:
        raise HTTPException(status_code=404, detail="Job not found")
    try:
        session = session_repository.get_session(UUID(job.target_id))
    except ValueError:
        session = None
    if (
        session is None
        or session.tenant_id != user.tenant_id
        or session.candidate_id != user.user_id
    ):
        raise HTTPException(status_code=404, detail="Job not found")
    try:
        require_candidate_session_accessible(session)
    except HTTPException as exc:
        raise HTTPException(status_code=404, detail="Job not found") from exc


@router.get("", response_model=JobStatusListResponse)
def list_jobs(
    status: str | None = Query(default=None),
    job_type: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "developer")),
) -> JobStatusListResponse:
    items = get_jobs_for_tenant(user.tenant_id, status=status, job_type=job_type, limit=limit)
    return JobStatusListResponse(items=items)


@router.get("/stale-leases", response_model=JobStatusListResponse)
def list_stale_leases(
    limit: int = Query(default=100, ge=1, le=500),
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "developer")),
) -> JobStatusListResponse:
    items = get_stale_leases_for_tenant(user.tenant_id, limit=limit)
    return JobStatusListResponse(items=items)


@router.get("/{job_id}", response_model=CandidateJobStatus | JobStatus)
def get_job(
    job_id: UUID,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "candidate")),
) -> CandidateJobStatus | JobStatus:
    status_payload = get_job_status(
        job_id,
        user.tenant_id,
        include_sensitive_generation_output=user.role in STAFF_OPERATIONAL_METADATA_ROLES,
    )
    if status_payload is None:
        raise HTTPException(status_code=404, detail="Job not found")
    _require_candidate_job_access(status_payload, user)
    if user.role == "candidate":
        return candidate_job_status(status_payload)
    return status_payload


@router.post("/{job_id}/requeue", response_model=JobStatus)
def requeue_job(
    job_id: UUID,
    user: UserContext = Depends(
        require_roles("admin", "hiring_manager", "hiring_specialist")
    ),
) -> JobStatus:
    try:
        status_payload = requeue_permanently_failed_job(
            job_id,
            user.tenant_id,
            request_id=get_request_id(),
        )
    except JobNotFailedPermanentError as exc:
        raise HTTPException(
            status_code=409,
            detail="job_not_failed_permanent",
        ) from exc
    except ScoringInputUnavailableError as exc:
        raise HTTPException(
            status_code=409,
            detail="scoring_input_unavailable",
        ) from exc
    if status_payload is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return status_payload


@router.get(
    "/{job_id}/result",
    response_model=CandidateJobStatus | JobResultResponse,
)
def get_job_result_payload(
    job_id: UUID,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "candidate")),
) -> CandidateJobStatus | JobResultResponse:
    status_payload = get_job_status(
        job_id,
        user.tenant_id,
        include_sensitive_generation_output=(
            user.role in STAFF_OPERATIONAL_METADATA_ROLES
        ),
    )
    if status_payload is None:
        raise HTTPException(status_code=404, detail="Job not found")
    _require_candidate_job_access(status_payload, user)
    if user.role == "candidate":
        return candidate_job_status(status_payload)
    # A job that wrote a retired score serves no result (L541); the candidate status above has no score.
    protocol = retired_job_result(job_id, user.tenant_id)
    if protocol is not None:
        raise ScoringProtocolRetiredError(protocol)
    result = get_job_result(
        job_id,
        user.tenant_id,
        include_operational_metadata=user.role in STAFF_OPERATIONAL_METADATA_ROLES,
        include_sensitive_generation_output=user.role in STAFF_OPERATIONAL_METADATA_ROLES,
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return result
