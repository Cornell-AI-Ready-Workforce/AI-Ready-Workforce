"""Job terminal writes are fenced on status, owner and attempt; claims close superseded attempts."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.principal_context import with_principal
from app.db.session import SessionLocal
from app.models.jobs import JobAttemptModel, JobRunModel
from app.services import jobs
from app.services.job_dispatch import worker_principal_for_tenant


def _add_job(**fields) -> str:
    job_id = str(uuid4())
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        db.add(JobRunModel(
            id=job_id, tenant_id="tenant_a", created_by="tester", job_type="memory_reindex",
            target_type="session", target_id=str(uuid4()), request_payload={},
            max_attempts=3, created_at=now, updated_at=now, **fields,
        ))
        db.commit()
    return job_id


def _attempts(job_id: str) -> list[tuple[int, str, str | None, bool]]:
    with SessionLocal() as db:
        rows = db.scalars(select(JobAttemptModel).where(JobAttemptModel.job_id == job_id)
                          .order_by(JobAttemptModel.attempt_no)).all()
        return [(row.attempt_no, row.status, row.error_code, row.completed_at is not None) for row in rows]


def _claim(worker_id: str, now: datetime):
    with with_principal(worker_principal_for_tenant("tenant_a")):
        return jobs._claim_next_job(worker_id=worker_id, now=now)


def test_reclaim_closes_the_attempt_that_lost_its_lease(client):
    job_id = _add_job(status="pending", attempt_count=0, next_attempt_at=datetime.now(timezone.utc))
    now = datetime.now(timezone.utc)
    assert _claim("crashed-worker", now) is not None
    later = now + timedelta(seconds=float(get_settings().worker_lease_seconds) + 1)
    assert _claim("next-worker", later) is not None

    assert _attempts(job_id) == [(1, "interrupted", "lease_expired", True), (2, "running", None, False)]


@pytest.mark.parametrize("outcome", ["complete", "fail"])
def test_released_attempt_cannot_write_a_terminal_state(client, monkeypatch, outcome):
    job_id = _add_job(status="pending", attempt_count=0, next_attempt_at=datetime.now(timezone.utc))

    def run_after_release(job):
        # The attempt keeps the attempt number but no longer owns the job.
        assert jobs.release_worker_jobs(tenant_id="tenant_a", worker_id="released-worker") == 1
        if outcome == "fail":
            raise RuntimeError("handler failed after release")
        return {"late": True}

    monkeypatch.setitem(jobs.JOB_TYPES, "memory_reindex",
                        replace(jobs.JOB_TYPES["memory_reindex"], run=run_after_release))
    assert jobs.process_jobs_once(worker_id="released-worker")

    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        assert (job.status, job.attempt_count, job.result_payload, job.error_code) == ("pending", 1, None, None)
        assert job.lease_owner is None and job.completed_at is None
    assert _attempts(job_id) == [(1, "interrupted", None, True)]


def test_release_closes_a_superseded_attempt_as_an_expired_lease(client):
    now = datetime.now(timezone.utc)
    job_id = _add_job(status="running", attempt_count=2, lease_owner="stopped-worker", lease_expires_at=now)
    with SessionLocal() as db:
        # A historical claim left attempt 1 running, but attempt 2 already ended.
        for attempt_no, status in ((1, "running"), (2, "failed")):
            db.add(JobAttemptModel(id=str(uuid4()), tenant_id="tenant_a", job_id=job_id,
                                   attempt_no=attempt_no, status=status, started_at=now,
                                   completed_at=now if status == "failed" else None))
        db.commit()

    assert jobs.release_worker_jobs(tenant_id="tenant_a", worker_id="stopped-worker") == 1

    assert _claim("stopped-worker", datetime.now(timezone.utc)) is not None
    assert jobs.release_worker_jobs(tenant_id="tenant_a", worker_id="stopped-worker") == 1

    with SessionLocal() as db:
        assert db.get(JobRunModel, job_id).max_attempts == 5  # Both shutdown releases were refunded.
    # The superseded attempt closes as a lost lease, so it does not use up a shutdown refund.
    assert _attempts(job_id) == [
        (1, "interrupted", "lease_expired", True), (2, "failed", None, True), (3, "interrupted", None, True),
    ]
