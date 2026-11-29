from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import logging
from unittest.mock import Mock
from uuid import uuid4

import pytest
from psycopg.errors import (
    QueryCanceled,
    TooManyConnections,
)
from sqlalchemy import event, select
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeoutError

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.jobs import JobAttemptModel, JobRunModel
from app.services import jobs


@pytest.mark.parametrize(
    "error,code,detail",
    [
        (
            QueryCanceled("private row content", info={ord("t"): b"job_runs"}),
            "database_timeout",
            "error_class=QueryCanceled; table=job_runs; statement=unknown; sqlstate=57014",
        ),
        (
            OperationalError(
                "SELECT * FROM job_runs WHERE target_id = %(secret)s",
                {"secret": "private parameter"},
                QueryCanceled("private row content"),
            ),
            "database_timeout",
            "error_class=OperationalError; table=job_runs; statement=SELECT; sqlstate=57014",
        ),
        (
            OperationalError(
                "SELECT * FROM job_runs WHERE target_id = %(secret)s",
                {"secret": "private parameter"},
                TooManyConnections("private row content"),
            ),
            "database_timeout",
            "connection; error_class=OperationalError; table=job_runs; statement=SELECT; sqlstate=53300",
        ),
        (
            PoolTimeoutError("private connection data"),
            "database_timeout",
            "connection; error_class=TimeoutError; table=unknown; statement=unknown; sqlstate=unknown",
        ),
        (KeyError("missing_key"), "internal_error", "error_class=KeyError"),
    ],
    ids=["query-canceled", "select", "connection-limit", "pool-timeout", "code-defect"],
)
def test_job_error_retries_and_preserves_safe_diagnostics(
    client, admin_headers, monkeypatch, caplog, error, code, detail
):
    settings = get_settings()
    monkeypatch.setattr(settings, "worker_retry_base_seconds", 2.0)
    monkeypatch.setattr(jobs.logger, "disabled", False)
    caplog.set_level(logging.INFO, logger="aiw.jobs")
    job_id = str(uuid4())
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        db.add(JobRunModel(
            id=job_id, tenant_id="tenant_a", created_by="tester", job_type="score",
            target_type="session", target_id=str(uuid4()), request_payload={},
            status="pending", attempt_count=0, max_attempts=3,
            created_at=now, updated_at=now, next_attempt_at=now,
        ))
        db.commit()

    def fail(_job):
        raise error

    monkeypatch.setitem(jobs.JOB_TYPES, "score", replace(jobs.JOB_TYPES["score"], run=fail))
    for attempt_no in range(1, 4):
        assert jobs.process_jobs_once()
        status = client.get(f"/v1/jobs/{job_id}", headers=admin_headers)
        assert status.status_code == 200
        payload = status.json()
        assert payload["status"] == ("failed_permanent" if attempt_no == 3 else "retrying")
        assert payload["attempt_count"] == attempt_no
        assert payload["error_code"] == payload["last_error_code"] == code
        assert payload["error_detail"] == payload["last_error_detail"] == detail
        with SessionLocal() as db:
            job = db.get(JobRunModel, job_id)
            attempt = db.scalar(select(JobAttemptModel).where(
                JobAttemptModel.job_id == job_id, JobAttemptModel.attempt_no == attempt_no,
            ))
            assert attempt.error_code == code
            assert attempt.error_detail == detail
            if attempt_no < 3:
                base = 30.0 if code == "database_timeout" else 2.0
                assert (job.next_attempt_at - job.updated_at).total_seconds() == base * 2 ** (attempt_no - 1)
                assert not jobs.process_jobs_once()
                job.next_attempt_at = now - timedelta(seconds=1)
                db.commit()
            else:
                assert job.next_attempt_at is None
                assert job.result_payload["error_code"] == code
                assert job.result_payload["error_detail"] == detail
    failures = [json.loads(record.message) for record in caplog.records if record.name == "aiw.jobs"
                and json.loads(record.message).get("error_code")]
    assert len(failures) == 3
    assert all(event["error_code"] == code for event in failures)
    assert all(event["error_detail"] == (detail if code == "database_timeout" else None) for event in failures)


@pytest.mark.parametrize("persistent", [False, True], ids=["once", "persistent"])
def test_database_timeout_during_completion_preserves_attempt(client, monkeypatch, persistent):
    job_id = str(uuid4())
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        db.add(JobRunModel(
            id=job_id, tenant_id="tenant_a", created_by="tester", job_type="memory_reindex",
            target_type="session", target_id=str(uuid4()), request_payload={},
            status="pending", attempt_count=0, max_attempts=1,
            created_at=now, updated_at=now, next_attempt_at=now,
        ))
        db.commit()
    monkeypatch.setitem(
        jobs.JOB_TYPES, "memory_reindex",
        replace(jobs.JOB_TYPES["memory_reindex"], run=lambda _job: {"ok": True}),
    )
    sleep = Mock()
    monkeypatch.setattr(jobs, "sleep", sleep)
    completion_writes = 0

    def fail_completion(_mapper, connection, target):
        nonlocal completion_writes
        if target.id == job_id and target.status == "completed":
            completion_writes += 1
            if persistent or completion_writes == 1:
                connection.exec_driver_sql("SET LOCAL statement_timeout = '1ms'")
                connection.exec_driver_sql("SELECT pg_sleep(0.1) FROM job_runs WHERE id = %s", (job_id,))

    event.listen(JobRunModel, "before_update", fail_completion)
    try:
        if persistent:
            with pytest.raises(OperationalError):
                jobs.process_jobs_once()
        else:
            assert jobs.process_jobs_once()
    finally:
        event.remove(JobRunModel, "before_update", fail_completion)
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        attempts = db.scalars(select(JobAttemptModel).where(JobAttemptModel.job_id == job_id)).all()
        assert job.status == ("running" if persistent else "completed")
        assert job.attempt_count == job.max_attempts == 1
        assert job.result_payload == (None if persistent else {"ok": True})
        assert job.error_code is None and job.error_detail is None
        assert len(attempts) == 1 and attempts[0].status == job.status
        assert attempts[0].error_code is None and attempts[0].error_detail is None
    assert completion_writes == (len(jobs._COMPLETION_WRITE_RETRY_DELAYS) + 1 if persistent else 2)
    assert sleep.call_count == completion_writes - 1
