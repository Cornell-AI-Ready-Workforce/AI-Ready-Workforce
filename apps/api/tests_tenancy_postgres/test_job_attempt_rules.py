"""The migrated indexes enforce attempt identity without blocking the next claim."""

from uuid import uuid4

import pytest
from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from app.models.jobs import JobAttemptModel, JobRunModel

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_new_running_attempt_requires_a_new_number_and_no_running_predecessor(owner_engine):
    tenant, job_id = uuid4().hex, uuid4().hex
    with owner_engine.connect() as conn, conn.begin() as transaction:
        conn.execute(insert(JobRunModel).values(
            id=job_id, tenant_id=tenant, created_by="seed", job_type="generate",
            target_type="probe", target_id="probe", status="running", request_payload={},
        ))

        def attempt(number, status):
            return insert(JobAttemptModel).values(
                id=uuid4().hex, tenant_id=tenant, job_id=job_id, attempt_no=number, status=status,
            )

        conn.execute(attempt(1, "running"))
        with pytest.raises(IntegrityError) as duplicate_number, conn.begin_nested():
            conn.execute(attempt(1, "completed"))
        assert duplicate_number.value.orig.diag.constraint_name == "uq_job_attempts_tenant_job_number"

        with pytest.raises(IntegrityError) as second_running, conn.begin_nested():
            conn.execute(attempt(2, "running"))
        assert second_running.value.orig.diag.constraint_name == "uq_job_attempts_one_running"

        conn.execute(update(JobAttemptModel).where(
            JobAttemptModel.tenant_id == tenant, JobAttemptModel.job_id == job_id,
            JobAttemptModel.status == "running",
        ).values(status="interrupted"))
        conn.execute(attempt(2, "running"))
        states = conn.execute(select(JobAttemptModel.attempt_no, JobAttemptModel.status).where(
            JobAttemptModel.tenant_id == tenant, JobAttemptModel.job_id == job_id,
        ).order_by(JobAttemptModel.attempt_no)).all()
        assert states == [(1, "interrupted"), (2, "running")]
        transaction.rollback()
