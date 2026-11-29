from __future__ import annotations

from dataclasses import replace
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.jobs import JobAttemptModel, JobRunModel
from app.models.entities import ScoreRunModel
# Imported at collection time: the autouse conftest fixture replaces this name with a fake.
from app.providers.litellm_provider import _default_completion_fn
from app.services import jobs
from app.services.jobs import process_jobs_once
from app.services.score_run import RubricProvenance, record_score_run
from helpers import ensure_session


class _ManualClock:
    def __init__(self, current: datetime) -> None:
        self._current = current
        self._lock = threading.Lock()

    def now(self) -> datetime:
        with self._lock:
            return self._current

    def advance(self, delta: timedelta) -> None:
        with self._lock:
            self._current += delta


def _seed_pending_job(*, now: datetime) -> str:
    job_id = str(uuid4())
    with SessionLocal() as db:
        db.add(
            JobRunModel(
                id=job_id,
                tenant_id="tenant_a",
                created_by="tester",
                job_type="memory_reindex",
                target_type="session",
                target_id=str(uuid4()),
                status="pending",
                request_payload={},
                attempt_count=0,
                max_attempts=3,
                created_at=now,
                updated_at=now,
                next_attempt_at=now,
            )
        )
        db.commit()
    return job_id


def _lease_expiry(job_id: str) -> datetime | None:
    with SessionLocal() as db:
        row = db.get(JobRunModel, job_id)
        assert row is not None
        return row.lease_expires_at


@pytest.mark.parametrize("stopped,max_attempts", [(False, 3), (True, 3), (True, 1)],
                         ids=["finishes-after-cap", "stopped-by-cap", "last-attempt-stopped"])
def test_runtime_limit_persists_owned_job_outcome(client, monkeypatch, stopped, max_attempts):
    import litellm

    clock = _ManualClock(datetime.now(timezone.utc) - timedelta(minutes=1))
    elapsed = [0.0]
    leases = []
    calls = []
    monkeypatch.setattr(jobs, "_now", clock.now)
    monkeypatch.setattr(jobs, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(get_settings(), "worker_job_max_runtime_seconds", 1800)
    monkeypatch.setattr(get_settings(), "worker_lease_seconds", 3)
    job_id = _seed_pending_job(now=clock.now())
    with SessionLocal() as db:
        row = db.get(JobRunModel, job_id)
        row.max_attempts = max_attempts
        db.commit()
    renew = jobs._JobLeaseHeartbeat._renew_once

    def tracked_renew(lease):
        result = renew(lease)
        leases.append(lease)
        elapsed[0] = 1805
        return result

    def completion(**kwargs):
        calls.append(1)
        return {"ok": True}

    def execute(_job):
        _wait_until(lambda: leases and leases[0].runtime_exceeded.is_set())
        clock.advance(timedelta(seconds=1805))
        if stopped:
            monkeypatch.setattr(time, "monotonic", jobs.monotonic)
            _default_completion_fn(model="test", timeout=1, num_retries=0)
        return {"ok": True}

    monkeypatch.setattr(jobs._JobLeaseHeartbeat, "_renew_once", tracked_renew)
    monkeypatch.setattr(jobs, "_execute_job_with_principal", execute)
    monkeypatch.setattr(litellm, "completion", completion)
    assert process_jobs_once(worker_id="worker", heartbeat_interval_seconds=0.01)
    assert len(leases) == 1
    assert calls == []
    with SessionLocal() as db:
        row = db.get(JobRunModel, job_id)
        attempt = db.query(JobAttemptModel).filter(JobAttemptModel.job_id == job_id).one()
        expected_status = ("retrying" if max_attempts > 1 else "failed_permanent") if stopped else "completed"
        assert row.status == expected_status
        assert row.attempt_count == 1
        assert row.lease_owner is None
        assert row.lease_expires_at is None
        assert attempt.status == ("failed" if stopped else "completed")
        assert attempt.completed_at == clock.now()
        if stopped:
            assert row.error_code == attempt.error_code == "job_runtime_exceeded"
            assert row.error_detail == attempt.error_detail == "job_runtime_exceeded; error_class=JobRuntimeExceeded"
        else:
            assert row.result_payload == {"ok": True}
            assert row.error_code is None
    # Clear both job guards before unrelated provider calls.
    _default_completion_fn(model="test", timeout=1, num_retries=0)
    assert calls == [1]


def test_committed_claim_reports_database_answer_before_handler(client, monkeypatch):
    job_id = _seed_pending_job(now=datetime.now(timezone.utc))
    answered = []

    def database_answered():
        with SessionLocal() as db:
            row = db.get(JobRunModel, job_id)
            assert row.status == "running"
            assert row.lease_owner == "mark-worker"
            assert row.attempt_count == 1
        answered.append(1)

    def execute(_job):
        assert answered == [1]
        return {"ok": True}

    monkeypatch.setattr(jobs, "_execute_job_with_principal", execute)
    assert process_jobs_once(worker_id="mark-worker", on_database_answered=database_answered)
    assert answered == [1]
    with SessionLocal() as db:
        assert db.get(JobRunModel, job_id).status == "completed"


class _WorkerCrash(BaseException):
    """Leave the committed claim running, bypassing normal handler failure."""


@pytest.mark.parametrize("max_attempts", [1, 3])
def test_expired_final_attempt_gets_one_recovery_claim(client, monkeypatch, max_attempts):
    # Keep advanced test leases overdue for dispatch's real wall clock too.
    clock = _ManualClock(datetime.now(timezone.utc) - timedelta(minutes=1))
    monkeypatch.setattr(jobs, "_now", clock.now)
    monkeypatch.setattr(get_settings(), "worker_lease_seconds", 3)
    job_id = _seed_pending_job(now=clock.now())
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        job.status = "running"
        job.attempt_count = max_attempts
        job.max_attempts = max_attempts
        job.lease_owner = "crashed-worker"
        job.lease_expires_at = clock.now() - timedelta(seconds=1)
        db.commit()

    executions = []

    def crash(job):
        executions.append(job.attempt_count)
        raise _WorkerCrash()

    monkeypatch.setitem(jobs.JOB_TYPES, "memory_reindex", replace(jobs.JOB_TYPES["memory_reindex"], run=crash))
    with pytest.raises(_WorkerCrash):
        process_jobs_once(worker_id="recovery-worker")
    assert executions == [max_attempts + 1]
    with SessionLocal() as db:
        assert db.get(JobRunModel, job_id).status == "running"

    clock.advance(timedelta(seconds=4))
    assert process_jobs_once(worker_id="next-worker")
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        assert job.status == "failed_permanent"
        assert job.error_code == "retry_exhausted"
        assert job.attempt_count == max_attempts + 2
        assert job.lease_owner is None
        assert job.lease_expires_at is None
    assert executions == [max_attempts + 1]
    assert not process_jobs_once()


def test_crash_loop_stops_after_four_handler_runs(client, monkeypatch):
    clock = _ManualClock(datetime.now(timezone.utc) - timedelta(minutes=1))
    monkeypatch.setattr(jobs, "_now", clock.now)
    monkeypatch.setattr(get_settings(), "worker_lease_seconds", 3)
    job_id = _seed_pending_job(now=clock.now())
    executions = []

    def crash(job):
        executions.append(job.attempt_count)
        raise _WorkerCrash()

    monkeypatch.setitem(jobs.JOB_TYPES, "memory_reindex", replace(jobs.JOB_TYPES["memory_reindex"], run=crash))
    for _ in range(4):
        with pytest.raises(_WorkerCrash):
            process_jobs_once()
        clock.advance(timedelta(seconds=4))

    assert process_jobs_once()
    assert executions == [1, 2, 3, 4]
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        assert job.status == "failed_permanent"
        assert job.error_code == "retry_exhausted"
        assert job.attempt_count == 5
        assert job.max_attempts == 3
    assert not process_jobs_once()


def test_exhausted_score_job_terminalizes_its_orphan_run(client, monkeypatch):
    from app.services.org_directory import ensure_organization

    ensure_organization("tenant_b")
    now = datetime.now(timezone.utc)
    session_id = ensure_session(uuid4())
    job_id = _seed_pending_job(now=now)
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        job.job_type = "score"
        job.target_id = session_id
        job.request_payload = {"session_id": session_id}
        job.status = "running"
        job.attempt_count = 4
        job.max_attempts = 3
        job.lease_owner = "crashed-worker"
        job.lease_expires_at = now - timedelta(seconds=1)
        db.commit()
    rubric = RubricProvenance("r1", "1.0", None)
    current_run = record_score_run(
        tenant_id="tenant_a", session_id=session_id, scorer_version="test", rubric=rubric,
    )
    orphan_run = record_score_run(
        tenant_id="tenant_a", session_id=session_id, scorer_version="test", rubric=rubric,
        status="running", is_current=False, job_id=job_id, job_attempt=4,
    )
    other_job_run = record_score_run(
        tenant_id="tenant_a", session_id=session_id, scorer_version="test", rubric=rubric,
        status="running", is_current=False, job_id=str(uuid4()), job_attempt=4,
    )
    other_tenant_run = record_score_run(
        tenant_id="tenant_b", session_id=ensure_session(uuid4(), tenant_id="tenant_b"),
        scorer_version="test", rubric=rubric, status="running", is_current=False,
        job_id=job_id, job_attempt=4,
    )
    executions = []
    monkeypatch.setitem(
        jobs.JOB_TYPES, "score",
        replace(jobs.JOB_TYPES["score"], run=lambda job: executions.append(job.id) or {}),
    )

    assert process_jobs_once()
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        assert job.status == "failed_permanent"
        assert job.error_code == "retry_exhausted"
        assert db.get(ScoreRunModel, orphan_run["id"]).status == "failed"
        current = db.get(ScoreRunModel, current_run["id"])
        assert current.status == "completed"
        assert current.is_current
        assert db.get(ScoreRunModel, other_job_run["id"]).status == "running"
        assert db.get(ScoreRunModel, other_tenant_run["id"]).status == "running"
    assert executions == []


def _wait_until(predicate, *, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        threading.Event().wait(0.005)
    raise AssertionError("condition was not met before the deadline")


def _heartbeat_threads(job_id: str) -> list[threading.Thread]:
    prefix = f"job-lease-heartbeat-{job_id}-"
    return [thread for thread in threading.enumerate() if thread.name.startswith(prefix)]


class _RecordingThread(threading.Thread):
    instances: list[_RecordingThread] = []

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.join_calls = 0
        self.instances.append(self)

    def join(self, timeout: float | None = None) -> None:
        self.join_calls += 1
        super().join(timeout=timeout)


def test_running_handler_renews_lease_before_another_worker_can_reclaim(
    client, monkeypatch
) -> None:
    import app.services.jobs as jobs_mod

    clock = _ManualClock(datetime(2026, 7, 21, 12, 0, tzinfo=timezone.utc))
    settings = get_settings()
    monkeypatch.setattr(settings, "worker_lease_seconds", 3.0)
    monkeypatch.setattr(jobs_mod, "_now", clock.now)
    job_id = _seed_pending_job(now=clock.now())
    executions: list[str | None] = []
    worker_b_results: list[bool] = []
    renewed_expiries: list[datetime] = []

    def slow_executor(job: JobRunModel) -> dict[str, str]:
        executions.append(job.lease_owner)
        if job.lease_owner == "worker-b":
            return {"executed_by": "worker-b"}

        original_expiry = _lease_expiry(job_id)
        assert original_expiry is not None
        clock.advance(timedelta(seconds=4))

        def lease_moved_forward() -> bool:
            current = _lease_expiry(job_id)
            if current is None or current <= original_expiry:
                return False
            renewed_expiries.append(current)
            return True

        _wait_until(lease_moved_forward)
        worker_b_results.append(
            process_jobs_once(
                worker_id="worker-b",
                heartbeat_interval_seconds=0.01,
            )
        )
        return {"executed_by": "worker-a"}

    monkeypatch.setattr(jobs_mod, "_execute_job_with_principal", slow_executor)

    assert process_jobs_once(
        worker_id="worker-a",
        heartbeat_interval_seconds=0.01,
    ) is True

    assert renewed_expiries
    assert worker_b_results == [False]
    assert executions == ["worker-a"]
    with SessionLocal() as db:
        row = db.get(JobRunModel, job_id)
        assert row is not None
        assert row.status == "completed"
        assert row.attempt_count == 1
        assert row.result_payload == {"executed_by": "worker-a"}


def test_heartbeat_stops_renewing_after_attempt_ownership_is_lost(
    client, monkeypatch, caplog
) -> None:
    import app.services.jobs as jobs_mod

    clock = _ManualClock(datetime(2026, 7, 21, 13, 0, tzinfo=timezone.utc))
    settings = get_settings()
    monkeypatch.setattr(settings, "worker_lease_seconds", 3.0)
    monkeypatch.setattr(jobs_mod, "_now", clock.now)
    job_id = _seed_pending_job(now=clock.now())
    heartbeat_stopped: list[bool] = []
    lease_after_reclaim: list[datetime] = []

    def losing_executor(job: JobRunModel) -> dict[str, str]:
        original_expiry = _lease_expiry(job_id)
        assert original_expiry is not None
        clock.advance(timedelta(seconds=1))
        _wait_until(
            lambda: (
                (current := _lease_expiry(job_id)) is not None
                and current > original_expiry
            )
        )

        with SessionLocal() as db:
            row = db.get(JobRunModel, job_id)
            assert row is not None
            row.attempt_count = int(row.attempt_count) + 1
            row.lease_expires_at = clock.now() + timedelta(seconds=30)
            db.commit()

        reclaimed_expiry = _lease_expiry(job_id)
        assert reclaimed_expiry is not None
        lease_after_reclaim.append(reclaimed_expiry)
        try:
            _wait_until(lambda: not _heartbeat_threads(job_id), timeout=0.5)
        except AssertionError:
            heartbeat_stopped.append(False)
        else:
            heartbeat_stopped.append(True)

        clock.advance(timedelta(seconds=60))
        threading.Event().wait(0.05)
        assert _lease_expiry(job_id) == reclaimed_expiry
        return {"executed_by": "stale-worker"}

    monkeypatch.setattr(jobs_mod, "_execute_job_with_principal", losing_executor)

    with caplog.at_level(logging.INFO, logger="aiw.jobs"):
        assert process_jobs_once(
            worker_id="worker-a",
            heartbeat_interval_seconds=0.01,
        ) is True

    assert heartbeat_stopped == [True]
    assert lease_after_reclaim
    assert not _heartbeat_threads(job_id)
    assert any(
        '"event": "job_lease_renewal_lost"' in record.getMessage()
        for record in caplog.records
    )
    with SessionLocal() as db:
        row = db.get(JobRunModel, job_id)
        assert row is not None
        assert row.attempt_count == 2
        assert row.lease_owner == "worker-a"
        assert row.lease_expires_at == lease_after_reclaim[0]
        assert row.result_payload is None


def test_transient_renewal_error_is_retried_before_lease_can_be_reclaimed(
    client, monkeypatch, caplog
) -> None:
    import app.services.jobs as jobs_mod

    clock = _ManualClock(datetime(2026, 7, 21, 14, 0, tzinfo=timezone.utc))
    settings = get_settings()
    monkeypatch.setattr(settings, "worker_lease_seconds", 3.0)
    monkeypatch.setattr(jobs_mod, "_now", clock.now)
    job_id = _seed_pending_job(now=clock.now())
    real_get_session_for_tenant = jobs_mod.get_session_for_tenant
    first_failure_seen = threading.Event()
    failure_lock = threading.Lock()
    failures_remaining = 1
    renewal_observed: list[bool] = []
    worker_b_results: list[bool] = []
    executions: list[str | None] = []

    def flaky_get_session_for_tenant(tenant_id: str):
        nonlocal failures_remaining
        if threading.current_thread().name.startswith(
            f"job-lease-heartbeat-{job_id}-"
        ):
            with failure_lock:
                if failures_remaining:
                    failures_remaining -= 1
                    first_failure_seen.set()
                    raise RuntimeError("transient renewal connection failure")
        return real_get_session_for_tenant(tenant_id)

    def executor(job: JobRunModel) -> dict[str, str]:
        executions.append(job.lease_owner)
        if job.lease_owner == "worker-b":
            return {"executed_by": "worker-b"}

        original_expiry = _lease_expiry(job_id)
        assert original_expiry is not None
        clock.advance(timedelta(seconds=4))
        assert first_failure_seen.wait(timeout=1)
        try:
            _wait_until(
                lambda: (
                    (current := _lease_expiry(job_id)) is not None
                    and current > original_expiry
                ),
                timeout=0.5,
            )
        except AssertionError:
            renewal_observed.append(False)
        else:
            renewal_observed.append(True)
            worker_b_results.append(
                process_jobs_once(
                    worker_id="worker-b",
                    heartbeat_interval_seconds=0.01,
                )
            )
        return {"executed_by": "worker-a"}

    monkeypatch.setattr(
        jobs_mod,
        "get_session_for_tenant",
        flaky_get_session_for_tenant,
    )
    monkeypatch.setattr(jobs_mod, "_execute_job_with_principal", executor)

    with caplog.at_level(logging.INFO, logger="aiw.jobs"):
        assert process_jobs_once(
            worker_id="worker-a",
            heartbeat_interval_seconds=0.01,
        ) is True

    assert renewal_observed == [True]
    assert worker_b_results == [False]
    assert executions == ["worker-a"]
    assert failures_remaining == 0
    assert sum(
        '"event": "job_lease_renewal_failed"' in record.getMessage()
        for record in caplog.records
    ) == 1
    assert not _heartbeat_threads(job_id)


@pytest.mark.parametrize("handler_raises", [False, True], ids=["return", "raise"])
def test_heartbeat_thread_joins_after_handler_exit(
    client, monkeypatch, handler_raises: bool
) -> None:
    import app.services.jobs as jobs_mod

    settings = get_settings()
    monkeypatch.setattr(settings, "worker_lease_seconds", 3.0)
    now = datetime.now(timezone.utc)
    job_id = _seed_pending_job(now=now)
    baseline_threads = threading.active_count()
    _RecordingThread.instances = []
    monkeypatch.setattr(jobs_mod, "Thread", _RecordingThread)

    def executor(job: JobRunModel) -> dict[str, str]:
        assert _RecordingThread.instances
        assert _RecordingThread.instances[0].is_alive()
        if handler_raises:
            raise RuntimeError("handler failed")
        return {"executed_by": "worker-a"}

    monkeypatch.setattr(jobs_mod, "_execute_job_with_principal", executor)

    assert process_jobs_once(
        worker_id="worker-a",
        heartbeat_interval_seconds=0.1,
    ) is True

    assert len(_RecordingThread.instances) == 1
    heartbeat_thread = _RecordingThread.instances[0]
    _wait_until(lambda: not heartbeat_thread.is_alive())
    assert heartbeat_thread.join_calls == 1
    assert not _heartbeat_threads(job_id)
    assert threading.active_count() == baseline_threads

    with SessionLocal() as db:
        row = db.get(JobRunModel, job_id)
        assert row is not None
        assert row.status == ("retrying" if handler_raises else "completed")
