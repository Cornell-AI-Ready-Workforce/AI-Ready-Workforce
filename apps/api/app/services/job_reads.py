"""Reads over many jobs that do not load whole job rows."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from uuid import UUID

from sqlalchemy import select

from app.db.router import get_session_for_tenant
from app.models.jobs import JobRunModel
from app.services.jobs import get_latest_job_for_target


def get_latest_job_states(tenant_id: str, *, target_type: str, job_type: str) -> dict[str, tuple[UUID, str]]:
    """The id and status of the most recent job of one type, by target id."""
    with get_session_for_tenant(tenant_id) as db:
        rows = db.execute(
            select(JobRunModel.target_id, JobRunModel.id, JobRunModel.status)
            .where(JobRunModel.tenant_id == tenant_id)
            .where(JobRunModel.target_type == target_type)
            .where(JobRunModel.job_type == job_type)
            .order_by(JobRunModel.created_at, JobRunModel.id)
        ).all()
    return {row.target_id: (UUID(row.id), row.status) for row in rows}


def permanently_failed_jobs(
    tenant_id: str, target_ids: Iterable[str], *, target_type: str, job_type: str,
) -> Iterator[tuple[str, UUID]]:
    """Each target whose most recent job failed permanently, with that job's id."""
    states = get_latest_job_states(tenant_id, target_type=target_type, job_type=job_type)
    for target_id in target_ids:
        if target_id not in states or states[target_id][1] != "failed_permanent":
            continue
        # Another retry or a newer job can commit after the read above.
        latest = get_latest_job_for_target(tenant_id, target_type=target_type, target_id=target_id, job_type=job_type)
        if latest is not None and latest.status == "failed_permanent":
            yield target_id, latest.job_id
