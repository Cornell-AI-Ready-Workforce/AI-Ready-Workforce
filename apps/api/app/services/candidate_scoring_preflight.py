from __future__ import annotations

from fastapi import HTTPException, status

from app.schemas.jobs import WorkerHealthResponse
from app.services.workers import get_worker_health

CANDIDATE_SCORING_WORKER_NOT_READY_DETAIL = (
    "Live scoring is temporarily unavailable because the scoring worker is not ready. "
    "Ask the AI-Ready Workforce team to restart the scoring worker, then try Submit again."
)
CANDIDATE_SCORING_WORKER_READY_DETAIL = "Live scoring worker is ready for this candidate assessment session."


def worker_health_ready_for_candidate_scoring(health: WorkerHealthResponse) -> bool:
    return (
        health.overall_status == "ok"
        and health.stale_leases == 0
        and any(worker.status == "ok" for worker in health.workers)
    )


def require_candidate_scoring_worker_ready(tenant_id: str) -> None:
    health = get_worker_health(tenant_id)
    if not worker_health_ready_for_candidate_scoring(health):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=CANDIDATE_SCORING_WORKER_NOT_READY_DETAIL,
        )
