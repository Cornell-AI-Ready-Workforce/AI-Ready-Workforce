"""Phase 1.2 expand — job-derived store auto-resolves tenant_id on insert.

JobAttemptModel carries job_id and resolves tenant_id from
job_runs.tenant_id. This is the last of the 12 PENDING_TENANT_ID_BACKFILL
models — once this commit lands, the pending count goes to 0 and Phase 1.4
takes over with the contract migration (NOT NULL + composite FKs).
"""

from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import select
from uuid import uuid4

from app.db.session import SessionLocal
from app.models.jobs import JobAttemptModel, JobRunModel
from app.repositories.store import store


def _seed_job_run(tenant_id: str = "tenant_a") -> str:
    """Create a JobRunModel row for the test and return its id."""
    job_id = str(uuid4())
    with SessionLocal() as db:
        db.add(
            JobRunModel(
                id=job_id,
                tenant_id=tenant_id,
                created_by="test_actor",
                job_type="generate",
                target_type="case",
                target_id="case_x",
                status="pending",
                request_payload={},
                attempt_count=0,
                max_attempts=3,
                created_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc),
            )
        )
        db.commit()
    return job_id


def test_job_attempt_setitem_resolves_tenant_id(client) -> None:
    # client fixture ensures the SQLite schema is created and tables cleared.
    job_id = _seed_job_run()
    attempt_id = str(uuid4())
    store.job_attempts[attempt_id] = {
        "id": attempt_id,
        "job_id": job_id,
        "attempt_no": 1,
        "status": "running",
    }
    with SessionLocal() as db:
        row = db.execute(
            select(JobAttemptModel).where(JobAttemptModel.id == attempt_id)
        ).scalar_one()
    assert row.tenant_id == "tenant_a"
