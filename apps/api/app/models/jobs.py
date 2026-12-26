from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    column,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.core.telemetry import current_trace_parent
from app.models.columns import _utc_now


class JobRunStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    RETRYING = "retrying"
    COMPLETED = "completed"
    FAILED_PERMANENT = "failed_permanent"


class JobAttemptStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    # Shutdown release, or a reclaim after the lease expired (error_code lease_expired).
    INTERRUPTED = "interrupted"


class JobDispatchSummaryModel(Base):
    """Phase 2A.1b — narrow GLOBAL_SHARED summary of pending jobs per tenant.

    Maintained by a trigger on ``job_runs``. The worker dispatcher reads
    from this table (no RLS) to discover which tenants have due work,
    then sets the PrincipalContext to that tenant before leasing — so
    the RLS-protected job_runs lease query sees only that tenant's jobs.

    The table holds tenant_id and counts only — no payload, no operational
    data. It is intentionally an index/key projection, not a security
    boundary.
    """

    __tablename__ = "job_dispatch_summary"

    tenant_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    pending_count: Mapped[int] = mapped_column(Integer, default=0)
    running_count: Mapped[int] = mapped_column(Integer, default=0)
    last_pending_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    earliest_lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now
    )


class IdempotencyCacheModel(Base):
    __tablename__ = "idempotency_cache"

    scope: Mapped[str] = mapped_column(String(255), primary_key=True)
    key: Mapped[str] = mapped_column(String(255), primary_key=True)
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class JobRunModel(Base):
    __tablename__ = "job_runs"
    __table_args__ = (
        CheckConstraint(column("status").in_([status.value for status in JobRunStatus]), name="ck_job_runs_status"),
        UniqueConstraint("tenant_id", "id", name="uq_job_runs_tenant_id_id"),
        Index("ix_job_runs_tenant_target_job", "tenant_id", "target_type", "target_id", "job_type"),
        Index("ix_job_runs_tenant_created", "tenant_id", "created_at"),
        # One job per key, in the scope that submit_job reads: the scope names the tenant and job type.
        Index(
            "uq_job_runs_idempotency",
            "idempotency_scope",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "ix_job_runs_queue_failures", "tenant_id", "status",
            postgresql_where=text(f"status IN ('{JobRunStatus.RUNNING}', '{JobRunStatus.FAILED_PERMANENT}')"),
        ),
        Index(
            "ix_job_runs_queue_completed", "tenant_id", "completed_at", "updated_at",
            postgresql_include=["job_type", "created_at"],
            postgresql_where=text(f"status = '{JobRunStatus.COMPLETED}'"),
        ),
        Index(
            "ix_job_runs_dispatch_pending_updated",
            "tenant_id",
            "updated_at",
            postgresql_where=text(f"status IN ('{JobRunStatus.PENDING}', '{JobRunStatus.RETRYING}')"),
        ),
        Index(
            "ix_job_runs_dispatch_running_lease",
            "tenant_id",
            "lease_expires_at",
            postgresql_where=text(
                f"status = '{JobRunStatus.RUNNING}' AND lease_expires_at IS NOT NULL"
            ),
        ),
        Index(
            "ix_job_runs_ready_pending",
            "tenant_id",
            "created_at",
            "id",
            postgresql_where=text(f"status = '{JobRunStatus.PENDING}'"),
        ),
        Index(
            "ix_job_runs_ready_retrying",
            "tenant_id",
            "next_attempt_at",
            "created_at",
            "id",
            postgresql_where=text(
                f"status = '{JobRunStatus.RETRYING}' AND next_attempt_at IS NOT NULL"
            ),
        ),
        Index(
            "ix_job_runs_ready_running",
            "tenant_id",
            "lease_expires_at",
            "created_at",
            "id",
            postgresql_where=text(
                f"status = '{JobRunStatus.RUNNING}' AND lease_expires_at IS NOT NULL"
            ),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    created_by: Mapped[str] = mapped_column(String(100))
    job_type: Mapped[str] = mapped_column(String(64), index=True)
    target_type: Mapped[str] = mapped_column(String(64))
    target_id: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), index=True)
    request_payload: Mapped[dict] = mapped_column(JSON)
    trace_parent: Mapped[str | None] = mapped_column(String(55), nullable=True, default=current_trace_parent)
    result_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    idempotency_scope: Mapped[str | None] = mapped_column(String(255), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(100), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class JobAttemptModel(Base):
    __tablename__ = "job_attempts"
    __table_args__ = (
        CheckConstraint(
            column("status").in_([status.value for status in JobAttemptStatus]), name="ck_job_attempts_status",
        ),
        Index("uq_job_attempts_tenant_job_number", "tenant_id", "job_id", "attempt_no", unique=True),
        Index(
            "uq_job_attempts_one_running",
            "tenant_id",
            "job_id",
            unique=True,
            postgresql_where=text(f"status = '{JobAttemptStatus.RUNNING}'"),
            sqlite_where=text(f"status = '{JobAttemptStatus.RUNNING}'"),
        ),
        ForeignKeyConstraint(
            ["tenant_id", "job_id"],
            ["job_runs.tenant_id", "job_runs.id"],
            name="fk_job_attempts_job_tenant",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    job_id: Mapped[str] = mapped_column(String(36), index=True)
    attempt_no: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32))
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkerHeartbeatModel(Base):
    __tablename__ = "worker_heartbeats"

    worker_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    last_job_id: Mapped[str | None] = mapped_column(String(36), nullable=True)


class ReleaseGateSnapshotModel(Base):
    __tablename__ = "release_gate_snapshots"
    __table_args__ = (
        UniqueConstraint("tenant_id", "gate_id", name="uq_release_gate_snapshots_tenant_gate"),
        Index("ix_release_gate_snapshots_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    gate_id: Mapped[str] = mapped_column(String(128), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    detail: Mapped[str] = mapped_column(Text)
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    manifest_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    manifest_schema: Mapped[str | None] = mapped_column(String(128), nullable=True)
    max_age_hours: Mapped[float] = mapped_column(Float, default=48.0)
    git_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    task_family_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    session_count: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(64), default="manifest")
    metadata_json: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    updated_by_user_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
