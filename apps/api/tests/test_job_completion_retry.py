"""Completion transaction regressions.

Only the two job tables use SQLite here. Claim dispatch and heartbeats are
stubbed; PostgreSQL lease and tenancy behavior stays in the integration suites.
"""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import logging
from types import SimpleNamespace
from unittest.mock import Mock

from psycopg.errors import DeadlockDetected, DiskFull, ProgramLimitExceeded, QueryCanceled, SerializationFailure
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeoutError
from sqlalchemy.orm import sessionmaker

from app.models.jobs import JobAttemptModel, JobRunModel
from app.services import job_dispatch, jobs


def _database_error():
    return OperationalError(None, None, QueryCanceled("private database detail"))


@pytest.fixture
def completion(monkeypatch, caplog):
    engine = create_engine("sqlite://")
    JobRunModel.__table__.create(engine)
    JobAttemptModel.__table__.create(engine)
    factory = sessionmaker(bind=engine, autoflush=False)
    now = datetime.now(timezone.utc)
    with factory() as db:
        db.add(JobRunModel(
            id="job", tenant_id="tenant", created_by="worker", job_type="memory_reindex",
            target_type="session", target_id="session", status="running", request_payload={},
            attempt_count=3, max_attempts=3, lease_owner="worker", lease_expires_at=now + timedelta(minutes=1),
            started_at=now, created_at=now, updated_at=now,
        ))
        db.add(JobAttemptModel(
            id="attempt", tenant_id="tenant", job_id="job", attempt_no=3, status="running", started_at=now,
        ))
        db.commit()

    db = factory()
    result = {"finished": "paid work"}
    handler = Mock(return_value=result)
    cleanup = Mock(return_value=False)
    writes = []

    def before_success_write(session, job, payload):
        assert session is db and payload is result
        assert job.status == "running" and job.result_payload is None
        writes.append(session.get_transaction())

    before_write = Mock(side_effect=before_success_write)
    sleep = Mock()
    monkeypatch.setitem(jobs.JOB_TYPES, "memory_reindex", replace(
        jobs.JOB_TYPES["memory_reindex"], run=handler, before_success_write=before_write,
        cleanup_uncommitted_result=cleanup,
    ))
    monkeypatch.setattr(jobs, "get_session_for_tenant", lambda _: db)
    monkeypatch.setattr(job_dispatch, "list_tenants_with_pending_jobs", lambda: ["tenant"])
    monkeypatch.setattr(jobs, "_claim_next_job", lambda **kwargs: ("tenant", "job", "attempt"))
    monkeypatch.setattr(jobs._JobLeaseHeartbeat, "start", lambda _: None)
    monkeypatch.setattr(jobs._JobLeaseHeartbeat, "stop", lambda _: None)
    monkeypatch.setattr(jobs, "sleep", sleep, raising=False)
    monkeypatch.setattr(jobs.logger, "disabled", False)
    caplog.set_level(logging.INFO, logger="aiw.jobs")
    try:
        yield SimpleNamespace(
            db=db, factory=factory, result=result, handler=handler, cleanup=cleanup,
            before_write=before_write, writes=writes, sleep=sleep,
        )
    finally:
        db.close()
        engine.dispose()


def _events(caplog, event):
    return [json.loads(record.message) for record in caplog.records
            if record.name == "aiw.jobs" and json.loads(record.message)["event"] == event]


def _assert_state(completion, status, attempt_status):
    with completion.factory() as db:
        job = db.get(JobRunModel, "job")
        attempts = db.scalars(select(JobAttemptModel)).all()
        assert job.status == status
        assert job.attempt_count == job.max_attempts == 3
        assert len(attempts) == 1
        attempt = attempts[0]
        assert attempt.attempt_no == 3 and attempt.status == attempt_status
        if status == "completed":
            assert job.result_payload == completion.result
            assert job.completed_at == job.updated_at == attempt.completed_at
            assert job.lease_owner is None and job.lease_expires_at is None
        elif status == "running":
            assert job.result_payload is None and job.completed_at is None
            assert job.lease_owner == "worker" and job.lease_expires_at is not None
            assert attempt.completed_at is None
        if attempt_status != "failed":
            assert job.error_code is None and job.error_detail is None
            assert attempt.error_code is None and attempt.error_detail is None


@pytest.mark.parametrize("failure,site", [
    (_database_error(), "commit"), (PoolTimeoutError("private"), "commit"),
    (QueryCanceled("private"), "commit"), (_database_error(), "hook"),
], ids=["operational", "pool-timeout", "query-canceled", "before-success-write"])
def test_last_attempt_completion_retries_without_losing_result(completion, monkeypatch, caplog, failure, site):
    commit = completion.db.commit
    if site == "commit":
        calls = Mock(side_effect=[failure, None])

        def flaky_commit():
            calls()
            commit()

        monkeypatch.setattr(completion.db, "commit", flaky_commit)
    else:
        before_write = completion.before_write.side_effect
        calls = Mock(side_effect=[failure, None])

        def flaky_hook(*args):
            before_write(*args)
            calls()

        completion.before_write.side_effect = flaky_hook

    assert jobs.process_jobs_once(worker_id="worker")
    _assert_state(completion, "completed", "completed")
    completion.handler.assert_called_once()
    completion.cleanup.assert_not_called()
    assert len(completion.writes) == 2 and completion.writes[0] is not completion.writes[1]
    assert len(_events(caplog, "job_completion_write_retry")) == 1
    assert len(_events(caplog, "job_completed")) == 1
    assert "private" not in caplog.text


def test_completion_retry_exhaustion_propagates_without_failing_attempt(completion, monkeypatch, caplog):
    failure = _database_error()
    real_commit = completion.db.commit

    def fail_completion_only():
        if completion.db.get(JobRunModel, "job").status == "completed":
            raise failure
        real_commit()

    commit = Mock(side_effect=fail_completion_only)
    monkeypatch.setattr(completion.db, "commit", commit)

    def cleanup_after_rollback(*args):
        assert not completion.db.in_transaction()
        return False

    completion.cleanup.side_effect = cleanup_after_rollback

    with pytest.raises(OperationalError) as caught:
        jobs.process_jobs_once(worker_id="worker")

    assert caught.value is failure
    _assert_state(completion, "running", "running")
    completion.handler.assert_called_once()
    completion.cleanup.assert_called_once_with("tenant", "job", completion.result)
    assert commit.call_count == len(jobs._COMPLETION_WRITE_RETRY_DELAYS) + 1
    assert len(_events(caplog, "job_completion_write_retry")) == commit.call_count - 1
    waits = [call.args[0] for call in completion.sleep.call_args_list]
    assert len(waits) == commit.call_count - 1 and 0 < sum(waits) <= 30
    assert len(set(completion.writes)) == commit.call_count


@pytest.mark.parametrize("error_type", [DeadlockDetected, SerializationFailure, ProgramLimitExceeded, DiskFull])
def test_nontransient_operational_error_records_failure_after_completion_retries(
    completion, monkeypatch, caplog, error_type,
):
    failure = OperationalError(None, None, error_type("private database detail"))
    real_commit = completion.db.commit

    def fail_completion_only():
        if completion.db.get(JobRunModel, "job").status == "completed":
            raise failure
        real_commit()

    commit = Mock(side_effect=fail_completion_only)
    monkeypatch.setattr(completion.db, "commit", commit)
    assert jobs.process_jobs_once(worker_id="worker")

    _assert_state(completion, "failed_permanent", "failed")
    assert len(completion.writes) == len(jobs._COMPLETION_WRITE_RETRY_DELAYS) + 1
    assert commit.call_count == len(completion.writes) + 1
    completion.handler.assert_called_once()
    completion.cleanup.assert_called_once_with("tenant", "job", completion.result)
    assert len(_events(caplog, "job_failed_permanent")) == 1
    assert "private" not in caplog.text


def test_completion_lost_ack_is_success_without_duplicate_write(completion, monkeypatch, caplog):
    commit = completion.db.commit

    def lost_ack():
        commit()
        raise _database_error()

    tracked_commit = Mock(side_effect=lost_ack)
    monkeypatch.setattr(completion.db, "commit", tracked_commit)
    assert jobs.process_jobs_once(worker_id="worker")

    _assert_state(completion, "completed", "completed")
    tracked_commit.assert_called_once()
    completion.before_write.assert_called_once()
    completion.handler.assert_called_once()
    completion.cleanup.assert_not_called()
    assert len(_events(caplog, "job_completion_ack_lost")) == 1
    assert not _events(caplog, "job_failed_permanent")


def test_completion_cleanup_recognizes_lost_ack_after_retry_reads_fail(completion, monkeypatch, caplog):
    commit = completion.db.commit
    failure = _database_error()

    def lost_ack():
        commit()
        monkeypatch.setattr(completion.db, "get", Mock(side_effect=failure))
        raise failure

    def cleanup_after_rollback(*args):
        assert not completion.db.in_transaction()
        _assert_state(completion, "completed", "completed")
        return True

    completion.cleanup.side_effect = cleanup_after_rollback
    tracked_commit = Mock(side_effect=lost_ack)
    monkeypatch.setattr(completion.db, "commit", tracked_commit)
    assert jobs.process_jobs_once(worker_id="worker")

    tracked_commit.assert_called_once()
    completion.cleanup.assert_called_once_with("tenant", "job", completion.result)
    assert completion.sleep.call_count == len(jobs._COMPLETION_WRITE_RETRY_DELAYS)
    assert len(_events(caplog, "job_completion_ack_lost")) == 1
    assert not _events(caplog, "job_failed_permanent")


@pytest.mark.parametrize("replacement_status", ["running", "completed"])
def test_completion_superseded_during_retry_skips_and_cleans_result(
    completion, monkeypatch, caplog, replacement_status,
):
    commit = Mock(side_effect=_database_error())
    monkeypatch.setattr(completion.db, "commit", commit)

    def supersede(_delay):
        # The failed completion must release its transaction before backoff.
        assert not completion.db.in_transaction()
        with completion.factory() as db:
            job = db.get(JobRunModel, "job")
            job.attempt_count = 4
            job.lease_owner = "new-worker"
            job.status = replacement_status
            job.result_payload = {"replacement": True} if replacement_status == "completed" else None
            db.commit()

    completion.sleep.side_effect = supersede
    assert jobs.process_jobs_once(worker_id="worker")

    completion.cleanup.assert_called_once_with("tenant", "job", completion.result)
    completion.handler.assert_called_once()
    commit.assert_called_once()
    with completion.factory() as db:
        job = db.get(JobRunModel, "job")
        assert job.status == replacement_status and job.attempt_count == 4
        assert job.lease_owner == "new-worker"
        assert job.result_payload == ({"replacement": True} if replacement_status == "completed" else None)
        assert db.get(JobAttemptModel, "attempt").status == "running"
    assert len(_events(caplog, "job_write_skipped_superseded")) == 1
    assert not _events(caplog, "job_completion_ack_lost")


def test_handler_database_error_on_last_attempt_still_fails_permanently(completion, caplog):
    completion.handler.side_effect = _database_error()
    assert jobs.process_jobs_once(worker_id="worker")

    _assert_state(completion, "failed_permanent", "failed")
    completion.before_write.assert_not_called()
    completion.cleanup.assert_not_called()
    completion.sleep.assert_not_called()
    assert not _events(caplog, "job_completion_write_retry")
    assert len(_events(caplog, "job_failed_permanent")) == 1


def test_nontransient_completion_error_keeps_failure_path(completion, caplog):
    completion.before_write.side_effect = ValueError("invalid completion")
    assert jobs.process_jobs_once(worker_id="worker")

    _assert_state(completion, "failed_permanent", "failed")
    completion.cleanup.assert_called_once_with("tenant", "job", completion.result)
    completion.sleep.assert_not_called()
    assert not _events(caplog, "job_completion_write_retry")
    assert len(_events(caplog, "job_failed_permanent")) == 1


def test_completion_retry_stops_after_slow_database_failure(completion, monkeypatch):
    elapsed = [0.0]
    monkeypatch.setattr(jobs, "monotonic", lambda: elapsed[0])

    def slow_failure():
        elapsed[0] += 31
        raise _database_error()

    commit = Mock(side_effect=slow_failure)
    monkeypatch.setattr(completion.db, "commit", commit)
    with pytest.raises(OperationalError):
        jobs.process_jobs_once(worker_id="worker")

    _assert_state(completion, "running", "running")
    commit.assert_called_once()
    completion.cleanup.assert_called_once_with("tenant", "job", completion.result)
    completion.sleep.assert_not_called()
