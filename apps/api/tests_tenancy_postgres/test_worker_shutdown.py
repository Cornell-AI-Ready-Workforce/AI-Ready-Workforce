from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.db.session import register_principal_session_listener
from app.models.jobs import JobAttemptModel, JobRunModel
from app.services import jobs


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


@pytest.mark.parametrize("earlier_interruptions", [0, 1, 2])
def test_shutdown_release_is_tenant_and_owner_scoped(owner_engine, runtime_engine, monkeypatch, earlier_interruptions):
    factory = sessionmaker(bind=runtime_engine, expire_on_commit=False)
    register_principal_session_listener(factory)
    monkeypatch.setattr(jobs, "get_session_for_tenant", lambda _tenant: factory())
    tenant_a, tenant_b = f"shutdown_a_{uuid4().hex}", f"shutdown_b_{uuid4().hex}"
    worker_id = "shutdown-worker"
    now = datetime.now(timezone.utc)
    cases = [(tenant_a, worker_id, "running"), (tenant_b, worker_id, "running"),
             (tenant_a, "other-worker", "running"), (tenant_a, worker_id, "completed")]
    job_ids = []
    with sessionmaker(bind=owner_engine)() as db:
        for index, (tenant, owner, status) in enumerate(cases):
            job_id = str(uuid4())
            job_ids.append(job_id)
            db.add(JobRunModel(
                id=job_id, tenant_id=tenant, created_by="tester", job_type="memory_reindex",
                target_type="session", target_id=str(uuid4()), status=status, request_payload={},
                result_payload={"preserved": True}, attempt_count=3, max_attempts=3,
                lease_owner=owner, lease_expires_at=now, created_at=now, updated_at=now,
            ))
            db.flush()
            db.add(JobAttemptModel(
                id=str(uuid4()), tenant_id=tenant, job_id=job_id, attempt_no=3,
                status=status, started_at=now,
            ))
            # Foreign tenants and other jobs must not consume this job's refund limit.
            for attempt_no in range(1, 3):
                interrupted = index != 0 or attempt_no <= earlier_interruptions
                db.add(JobAttemptModel(
                    id=str(uuid4()), tenant_id=tenant, job_id=job_id, attempt_no=attempt_no,
                    status="interrupted" if interrupted else "failed", started_at=now, completed_at=now,
                ))
        db.commit()

    assert jobs.release_worker_jobs(tenant_id=tenant_a, worker_id=worker_id) == 1
    assert jobs.release_worker_jobs(tenant_id=tenant_a, worker_id=worker_id) == 0
    with sessionmaker(bind=owner_engine)() as db:
        for index, job_id in enumerate(job_ids):
            job = db.get(JobRunModel, job_id)
            assert job.status == ("pending" if index == 0 else cases[index][2])
            assert job.attempt_count == 3
            assert job.max_attempts == (4 if index == 0 and earlier_interruptions < 2 else 3)
            assert job.lease_owner == (None if index == 0 else cases[index][1])
            assert job.result_payload == {"preserved": True}
            attempt = db.scalar(select(JobAttemptModel).where(
                JobAttemptModel.job_id == job_id, JobAttemptModel.attempt_no == 3,
            ))
            if index == 0:
                assert attempt.status == "interrupted"
                assert attempt.completed_at is not None
            else:
                assert attempt.status == cases[index][2]
