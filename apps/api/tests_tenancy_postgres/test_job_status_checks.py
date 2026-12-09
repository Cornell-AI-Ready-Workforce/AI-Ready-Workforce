"""The migrated CHECKs enforce the same values as the ORM metadata."""

from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import insert, inspect, select, update
from sqlalchemy.exc import IntegrityError

from app.models.jobs import JobAttemptModel, JobAttemptStatus, JobRunModel, JobRunStatus
from app.models.sessions import SessionModel, SessionStatus
from tests.rubric_backfill_fixtures import Seed

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]

STATUS_MODELS = (
    (SessionModel, SessionStatus, "ck_sessions_status"),
    (JobRunModel, JobRunStatus, "ck_job_runs_status"),
    (JobAttemptModel, JobAttemptStatus, "ck_job_attempts_status"),
)


def _job(conn, tenant):
    job_id = uuid4().hex
    conn.execute(insert(JobRunModel).values(
        id=job_id, tenant_id=tenant, created_by="seed", job_type="generate",
        target_type="probe", target_id="probe", status="pending", request_payload={},
    ))
    return job_id


@pytest.mark.parametrize("model,statuses,constraint", STATUS_MODELS)
def test_migrated_status_check(owner_engine, model, statuses, constraint):
    with owner_engine.connect() as conn, conn.begin() as transaction:
        tenant = uuid4().hex
        seed = Seed(conn)
        if model is SessionModel:
            rubric = seed.rubric()
            row_id = seed.session(tenant, seed.family(tenant, rubric), rubric)
        else:
            row_id = job_id = _job(conn, tenant)
            if model is JobAttemptModel:
                row_id = uuid4().hex
                conn.execute(insert(JobAttemptModel).values(
                    id=row_id, tenant_id=tenant, job_id=job_id, attempt_no=1, status="running",
                ))

        statement = update(model).where(model.id == row_id)
        for status in statuses:
            conn.execute(statement.values(status=status))
            assert conn.scalar(select(model.status).where(model.id == row_id)) == status
        with pytest.raises(IntegrityError) as error, conn.begin_nested():
            conn.execute(statement.values(status="not_a_status"))
        assert error.value.orig.diag.constraint_name == constraint
        transaction.rollback()


def test_status_migration_rolls_back_all_checks_on_invalid_stored_attempt(owner_engine):
    scripts = ScriptDirectory(str(Path(__file__).resolve().parents[1] / "alembic"))
    migration = scripts.get_revision("20261209_0001_job_status_checks").module

    with owner_engine.connect() as conn, conn.begin() as transaction:
        with Operations.context(MigrationContext.configure(conn)):
            migration.downgrade()
            tenant = uuid4().hex
            job_id = _job(conn, tenant)
            conn.execute(insert(JobAttemptModel).values(
                id=uuid4().hex, tenant_id=tenant, job_id=job_id, attempt_no=1, status="not_a_status",
            ))
            with pytest.raises(IntegrityError) as error, conn.begin_nested():
                migration.upgrade()
            assert error.value.orig.diag.constraint_name == "ck_job_attempts_status"
            for model, _, constraint in STATUS_MODELS:
                checks = inspect(conn).get_check_constraints(model.__tablename__)
                assert constraint not in {item["name"] for item in checks}
        transaction.rollback()
