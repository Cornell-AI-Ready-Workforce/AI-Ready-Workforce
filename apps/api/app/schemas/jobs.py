from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    Field,
)


class JobAccepted(BaseModel):
    job_id: UUID
    status: str
    submitted_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class JobStatus(BaseModel):
    job_id: UUID
    status: str
    stage: Literal["evaluating", "summarizing", "reviewing"] | None = None
    job_type: str | None = None
    target_type: str | None = None
    target_id: str | None = None
    progress: int = 0
    current_step: str | None = None
    error_code: str | None = None
    error_detail: str | None = None
    submitted_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    next_attempt_at: datetime | None = None
    lease_owner: str | None = None
    lease_expires_at: datetime | None = None
    attempt_count: int = 0
    max_attempts: int = 0
    last_error_code: str | None = None
    last_error_detail: str | None = None
    failed_step: str | None = None
    request_id: str | None = None


class CandidateJobStatus(BaseModel):
    """Minimal candidate-safe polling state for a session-scoped job."""

    job_id: UUID
    status: str
    stage: Literal["evaluating", "summarizing", "reviewing"] | None = None
    progress: int = 0
    current_step: str | None = None
    error_code: str | None = None


class JobStatusListResponse(BaseModel):
    items: list[JobStatus] = Field(default_factory=list)


class SLOProbeResult(BaseModel):
    status: str
    latency_ms: int
    detail: dict[str, Any] = Field(default_factory=dict)


class SLOProbeResponse(BaseModel):
    overall_status: str
    probes: dict[str, SLOProbeResult] = Field(default_factory=dict)


class WorkerStatus(BaseModel):
    worker_id: str
    last_seen_at: datetime
    seconds_since_last_seen: int
    status: str
    last_job_id: str | None = None


class WorkerHealthResponse(BaseModel):
    overall_status: str
    workers: list[WorkerStatus] = Field(default_factory=list)
    stale_leases: int = 0
    checked_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class JobResultResponse(BaseModel):
    job_id: UUID
    status: str
    result: dict[str, Any]
    request_id: str | None = None
