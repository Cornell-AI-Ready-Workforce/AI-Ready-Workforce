"""Compare release SQL with compiled Alembic and model DDL without a live database."""

from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
import re

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import CheckConstraint, create_engine, insert, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import AddConstraint, CreateIndex

from app.models.instruments import TaskFamilyModel
from app.models.jobs import JobAttemptModel, JobRunModel
from app.models.sessions import SessionModel

API = Path(__file__).resolve().parents[1]
ONE_SHOTS = API.parents[1] / "deploy" / "aws" / "one-shots"
SCRIPTS = ScriptDirectory(str(API / "alembic"))


def _upgrade(revision):
    output = StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql", opts={"as_sql": True, "output_buffer": output},
    )
    with Operations.context(context):
        SCRIPTS.get_revision(revision).module.upgrade()
    sql = re.sub(r"(?m)^(?:BEGIN|COMMIT|SET LOCAL .+);\s*", "", output.getvalue())
    return " ".join(sql.replace("%%", "%").split())


def test_status_one_shot_matches_alembic():
    install = (ONE_SHOTS / "job-status-checks.sql").read_text()
    validate = (ONE_SHOTS / "job-status-validate.sql").read_text()
    ddl = re.findall(r"ALTER TABLE [^;]+;", install + validate)
    assert " ".join(" ".join(ddl).split()).replace("public.", "") == _upgrade("20261209_0001_job_status_checks")


def test_concurrent_attempt_builds_and_guard_match_alembic():
    revision = "20261209_0002_job_attempt_rules"
    guard = SCRIPTS.get_revision(revision).module.COUNTER_GUARD_SQL.strip()
    builds = []
    for name in ("job-attempt-index-number.sql", "job-attempt-index-running.sql"):
        ddl, = re.findall(r"(?m)^CREATE UNIQUE INDEX CONCURRENTLY [^;]+;", (ONE_SHOTS / name).read_text())
        builds.append(ddl.replace(" CONCURRENTLY", "").replace("public.", ""))
    for name in ("job-attempt-index-preflight.sql", "job-attempt-rules.sql"):
        assert guard in (ONE_SHOTS / name).read_text()
    assert " ".join((guard + "; " + " ".join(builds)).split()) == _upgrade(revision)


def test_dispatch_one_shot_matches_alembic():
    revision = "20261209_0003_dispatch_summary"
    sql = (ONE_SHOTS / "job-dispatch-summary-lock.sql").read_text()
    predecessor = SCRIPTS.get_revision(revision).down_revision
    ddl = []
    for transaction in sql.split("BEGIN;\n")[1:]:
        assert f"ARRAY['{predecessor}']::varchar[]" in transaction
        body = transaction.split("END $$;", 1)[1].split("COMMIT;", 1)[0]
        ddl.append(body.split("UPDATE alembic_version", 1)[0])
    assert f"SET version_num = '{revision}'" in sql
    assert f"WHERE version_num = '{predecessor}';" in sql
    assert " ".join(" ".join(ddl).split()) == _upgrade(revision)


@pytest.mark.parametrize(("table", "name"), [
    (SessionModel.__table__, "ck_sessions_status"),
    (JobRunModel.__table__, "ck_job_runs_status"),
    (JobAttemptModel.__table__, "ck_job_attempts_status"),
])
def test_status_check_ddl_matches_model(table, name):
    check = next(item for item in table.constraints if isinstance(item, CheckConstraint) and item.name == name)
    ddl = str(AddConstraint(check, isolate_from_table=False).compile(dialect=postgresql.dialect()))
    assert ddl + " NOT VALID;" in _upgrade("20261209_0001_job_status_checks")


def test_attempt_rules_ddl_matches_model():
    table = JobAttemptModel.__table__
    upgrade = _upgrade("20261209_0002_job_attempt_rules")
    for name in ("uq_job_attempts_tenant_job_number", "uq_job_attempts_one_running"):
        index = next(item for item in table.indexes if item.name == name)
        assert str(CreateIndex(index).compile(dialect=postgresql.dialect())) + ";" in upgrade


def test_sqlite_metadata_keeps_the_status_checks():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    sessions = SessionModel.__table__
    jobs = JobRunModel.__table__
    attempts = JobAttemptModel.__table__
    now = datetime.now(timezone.utc)
    try:
        TaskFamilyModel.metadata.create_all(engine, tables=[sessions, jobs, attempts])
        with engine.begin() as conn:
            conn.execute(insert(sessions).values(
                id="session", tenant_id="tenant", task_family_id="family", candidate_id="seed", policy={},
                instrument_case_id="case", instrument_case_title="Seed", instrument_assessment_format="probe",
                status="active", created_at=now, updated_at=now,
            ))
            conn.execute(insert(jobs).values(
                id="job", tenant_id="tenant", created_by="seed", job_type="generate",
                target_type="probe", target_id="probe", request_payload={}, status="pending",
            ))
            conn.execute(insert(attempts).values(
                id="attempt", tenant_id="tenant", job_id="job", attempt_no=1, status="running",
            ))
            for table in (sessions, jobs, attempts):
                with pytest.raises(IntegrityError, match=f"ck_{table.name}_status"):
                    conn.execute(update(table).values(status="not_a_status"))
    finally:
        engine.dispose()


def test_sqlite_running_index_does_not_limit_other_attempts():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    jobs, attempts = JobRunModel.__table__, JobAttemptModel.__table__
    try:
        jobs.metadata.create_all(engine, tables=[jobs, attempts])
        with engine.begin() as conn:
            conn.execute(insert(jobs).values(
                id="job", tenant_id="tenant", created_by="seed", job_type="generate",
                target_type="probe", target_id="probe", request_payload={}, status="running",
            ))
            attempt = insert(attempts).values(tenant_id="tenant", job_id="job")
            conn.execute(attempt.values(id="one", attempt_no=1, status="completed"))
            conn.execute(attempt.values(id="two", attempt_no=2, status="running"))
            with pytest.raises(IntegrityError) as error:
                conn.execute(attempt.values(id="three", attempt_no=3, status="running"))
            assert str(error.value.orig) == "UNIQUE constraint failed: job_attempts.tenant_id, job_attempts.job_id"
    finally:
        engine.dispose()
