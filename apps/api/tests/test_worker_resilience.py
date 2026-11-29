"""Worker recovery checks that can run with pytest --noconftest."""

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import datetime, timezone
import json
import logging
import random
from threading import Event
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import litellm
import psycopg
import pytest
from sqlalchemy.exc import InvalidatePoolError, OperationalError, ProgrammingError, TimeoutError as PoolTimeoutError

from app.providers.litellm_provider import _default_completion_fn
from app.services import job_dispatch, jobs
from app.workers import main as worker


@pytest.fixture
def settings(tmp_path, monkeypatch):
    value = SimpleNamespace(
        worker_concurrency=1,
        worker_heartbeat_interval_seconds=0.5,
        worker_poll_interval_seconds=0.01,
        worker_heartbeat_file=str(tmp_path / "heartbeat"),
        worker_heartbeat_file_stale_after_seconds=2,
        worker_job_max_runtime_seconds=1800,
        database_statement_timeout_ms=30_000,
        assessment_autorevoke_interval_seconds=3600,
        session_timebox_sweep_interval_seconds=60,
    )
    monkeypatch.setattr(worker, "touch_worker_heartbeat", lambda *a, **k: None)
    monkeypatch.setattr(worker, "_emit_job_queue_metrics", lambda _: None)
    monkeypatch.setattr(worker, "enqueue_assessment_autorevoke_jobs", lambda: 0)
    monkeypatch.setattr(worker, "enqueue_session_timebox_sweep_jobs", lambda: 0)
    monkeypatch.setattr(worker.logger, "disabled", False)
    monkeypatch.setattr(worker, "get_settings", lambda: value)
    return value


@pytest.mark.parametrize("failure", [
    OperationalError("SELECT private", {"private": "payload"}, psycopg.errors.AdminShutdown("private")),
    psycopg.OperationalError("connection refused: private"),
    psycopg.OperationalError("server closed the connection unexpectedly: private"),
    OperationalError(None, None, psycopg.OperationalError("SSL error: unexpected eof: private")),
    InvalidatePoolError("private"),
    PoolTimeoutError("private"),
])
def test_dispatch_recovers_after_database_error(settings, monkeypatch, caplog, failure):
    stop = Event()
    calls = []

    def dispatch(**kwargs):
        calls.append(kwargs["worker_id"])
        if len(calls) == 1:
            raise failure
        stop.set()
        return True

    monkeypatch.setattr(worker, "process_jobs_once", dispatch)
    with caplog.at_level(logging.WARNING, logger="aiw.worker"):
        worker._run_worker(settings, once=False, stop_event=stop)

    assert len(calls) == 2
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings and type(failure).__name__ in warnings[0].message
    assert "private" not in caplog.text
    assert "worker_slot_crashed" not in caplog.text


@pytest.mark.parametrize("failure", [
    ValueError("code defect"),
    ProgrammingError(None, None, psycopg.errors.UndefinedTable("missing table")),
    OperationalError(None, None, psycopg.errors.InvalidPassword("wrong credentials")),
])
def test_nontransient_dispatch_error_still_crashes(settings, monkeypatch, failure):
    def dispatch(**kwargs):
        raise failure

    monkeypatch.setattr(worker, "process_jobs_once", dispatch)
    with pytest.raises(type(failure)) as caught:
        worker._run_worker(settings, once=False)
    assert caught.value is failure


@pytest.mark.parametrize("message", ["password authentication failed", "unknown driver failure"])
def test_unclassified_operational_error_is_not_retried(message):
    from app.core.database_errors import is_transient_database_error

    assert not is_transient_database_error(psycopg.OperationalError(message))


def test_worker_survives_first_heartbeat_write_failure(settings, monkeypatch):
    stop = Event()
    recovered = Event()
    calls = []

    def touch(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise InvalidatePoolError()
        recovered.set()

    def dispatch(**kwargs):
        assert recovered.wait(4)
        stop.set()
        return True

    monkeypatch.setattr(worker, "touch_worker_heartbeat", touch)
    monkeypatch.setattr(worker, "process_jobs_once", dispatch)
    worker._run_worker(settings, once=False, stop_event=stop)
    assert recovered.is_set()


def test_database_backoff_caps_resets_and_stops(monkeypatch):
    stop = MagicMock(spec=Event)
    stop.is_set.return_value = False
    monkeypatch.setattr(worker.random, "uniform", random.Random(1).uniform)
    failures = [0]

    def flaky():
        failures[0] += 1
        if failures[0] <= 12:
            raise InvalidatePoolError()
        return True

    assert worker._retry_database_operation(flaky, operation="dispatch", stop_event=stop)
    waits = [call.args[0] for call in stop.wait.call_args_list]
    assert len(waits) == 12
    assert 0.5 <= waits[0] <= 1
    assert all(15 <= wait <= 30 for wait in waits[5:])
    assert len(set(waits[5:])) > 1
    failures[0] = 0
    stop.wait.side_effect = lambda _: setattr(stop.is_set, "return_value", True)
    assert worker._retry_database_operation(flaky, operation="heartbeat", stop_event=stop) is None
    assert failures == [1]
    assert 0.5 <= stop.wait.call_args.args[0] <= 1


@pytest.mark.parametrize("retry", [False, True], ids=["next-call", "retry"])
def test_attempt_change_stops_provider_calls_within_one_renewal(monkeypatch, retry):
    job = SimpleNamespace(id="job", tenant_id="tenant", job_type="memory_reindex",
                          attempt_count=1, max_attempts=3)
    attempt = SimpleNamespace(attempt_no=1)
    db = MagicMock()
    db.__enter__.return_value = db
    db.get.side_effect = lambda model, _: job if model is jobs.JobRunModel else attempt
    monkeypatch.setattr(jobs, "get_session_for_tenant", lambda _: db)
    monkeypatch.setattr(job_dispatch, "list_tenants_with_pending_jobs", lambda: ["tenant"])
    monkeypatch.setattr(jobs, "_claim_next_job", lambda **kwargs: ("tenant", "job", "attempt"))
    monkeypatch.setattr(jobs, "_worker_still_owns_job", lambda *a, **k: job.attempt_count == 1)
    leases = []
    calls = []

    def renew(lease):
        leases.append(lease)
        return job.attempt_count == lease.claimed_attempt

    def completion(**kwargs):
        calls.append(1)
        if len(calls) == 1:
            job.attempt_count += 1
            deadline = time.monotonic() + 1
            while not leases and time.monotonic() < deadline:
                time.sleep(0.001)
            assert leases and leases[0].ownership_lost.wait(1)
            if retry:
                raise litellm.ServiceUnavailableError("test", "test", "test")
        return {"ok": True}

    def execute(_job):
        # Scoring and hedging carry their context into provider threads this way.
        with ThreadPoolExecutor(max_workers=1) as pool:
            for _ in range(1 if retry else 2):
                pool.submit(copy_context().run, _default_completion_fn,
                            model="test", timeout=1, num_retries=1).result()
        return {"ok": True}

    monkeypatch.setattr(jobs._JobLeaseHeartbeat, "_renew_once", renew)
    monkeypatch.setattr(jobs, "_execute_job_with_principal", execute)
    monkeypatch.setattr(litellm, "completion", completion)
    assert jobs.process_jobs_once(heartbeat_interval_seconds=0.01)
    assert calls == [1]
    assert job.attempt_count == 2
    db.commit.assert_not_called()
    # The ownership context must not escape the job into unrelated calls.
    _default_completion_fn(model="test", timeout=1, num_retries=0)
    assert calls == [1, 1]


def test_database_retry_attempts_keep_slot_fresh(settings, monkeypatch):
    clock = [550.0]
    settings.worker_heartbeat_file_stale_after_seconds = 600
    slot = worker._WorkerSlot(last_progress_at=0)
    stop = MagicMock(spec=Event)
    stop.is_set.return_value = False
    stop.wait.side_effect = lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    monkeypatch.setattr(worker, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(worker.random, "uniform", lambda *a: 1)
    attempts = []

    def dispatch(**kwargs):
        attempts.append(clock[0])
        # Initial connect plus bounded recovery can outlast main's progress window.
        if len(attempts) <= 4:
            clock[0] += 130
            raise psycopg.errors.ConnectionTimeout("connection timeout expired")
        assert clock[0] - 0 > 600  # Last job/provider progress would now be stale.
        assert clock[0] - slot.last_progress_at < 600
        stop.is_set.return_value = True
        return True

    monkeypatch.setattr(worker, "process_jobs_once", dispatch)
    worker._run_worker_slot(slot=slot, worker_id="test", poll_interval_seconds=0.01, stop_event=stop)
    assert slot.exception is None
    assert len(attempts) == 5


@pytest.mark.parametrize("failure,recovers", [
    (PoolTimeoutError(), False),
    (OperationalError(None, None, psycopg.errors.QueryCanceled()), True),
])
def test_database_retry_window_is_bounded(monkeypatch, failure, recovers):
    clock = [0.0]
    calls = []
    stop = MagicMock(spec=Event)
    stop.is_set.return_value = False
    stop.wait.side_effect = lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    monkeypatch.setattr(worker, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(worker, "get_settings", lambda: SimpleNamespace(
        worker_heartbeat_file_stale_after_seconds=3, database_statement_timeout_ms=30_000,
    ))
    monkeypatch.setattr(worker.random, "uniform", lambda *a: 1)

    def dispatch():
        calls.append(1)
        # Also bound the unchanged implementation so the regression cannot hang.
        if len(calls) == (3 if recovers else 10):
            return True
        raise failure

    if recovers:
        for _ in range(2):
            calls.clear()
            assert worker._retry_database_operation(dispatch, operation="dispatch", stop_event=stop)
        assert clock[0] == 4  # A success resets the continuous-failure window.
    else:
        with pytest.raises(type(failure)) as caught:
            worker._retry_database_operation(dispatch, operation="dispatch", stop_event=stop)
        assert caught.value is failure
        assert clock[0] == 3


def test_lease_renewal_stops_after_max_runtime(monkeypatch):
    clock = [0.0]
    calls = []
    monkeypatch.setattr(jobs, "get_settings", lambda: SimpleNamespace(worker_job_max_runtime_seconds=10))
    monkeypatch.setattr(jobs, "monotonic", lambda: clock[0], raising=False)

    def renew(_lease):
        calls.append(1)
        clock[0] = 11
        return True

    monkeypatch.setattr(jobs._JobLeaseHeartbeat, "_renew_once", renew)
    lease = jobs._JobLeaseHeartbeat(
        tenant_id="tenant", job_id="job", job_type="memory_reindex", worker_id="worker",
        claimed_attempt=1, lease_seconds=3, clock=lambda: datetime.now(timezone.utc), interval_seconds=0.01,
    )
    lease.start()
    try:
        assert lease.runtime_exceeded.wait(0.5)
    finally:
        lease.stop()
    assert calls == [1]
    assert not lease.ownership_lost.is_set()
    assert not lease._thread.is_alive()


@pytest.mark.parametrize("retry", [False, True], ids=["next-call", "retry"])
def test_runtime_limit_blocks_provider_during_blocked_renewal(monkeypatch, retry):
    import tenacity

    from app.providers import litellm_provider
    from app.providers.llm_call_context import JobRuntimeExceeded

    clock = [1000.0]
    entered = Event()
    release = Event()
    leases = []
    calls = []
    # Repeat the claim setup to keep this renewal regression independent of lease-loss tests.
    job = SimpleNamespace(id="job", tenant_id="tenant", job_type="memory_reindex",
                          attempt_count=1, max_attempts=3, trace_parent=None)
    attempt = SimpleNamespace(attempt_no=1)
    db = MagicMock()
    db.__enter__.return_value = db
    db.get.side_effect = lambda model, _: job if model is jobs.JobRunModel else attempt
    monkeypatch.setattr(jobs, "get_session_for_tenant", lambda _: db)
    monkeypatch.setattr(job_dispatch, "list_tenants_with_pending_jobs", lambda: ["tenant"])
    monkeypatch.setattr(jobs, "_claim_next_job", lambda **kwargs: ("tenant", "job", "attempt"))
    monkeypatch.setattr(jobs, "_worker_still_owns_job", lambda *a, **k: True)
    monkeypatch.setattr(jobs, "get_settings", lambda: SimpleNamespace(
        worker_job_max_runtime_seconds=10, worker_lease_seconds=3,
    ))
    monkeypatch.setattr(jobs, "monotonic", lambda: clock[0])
    monkeypatch.setattr(litellm_provider, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=time.sleep))
    monkeypatch.setattr(tenacity, "wait_exponential", lambda **kwargs: tenacity.wait_none())

    def renew(lease):
        leases.append(lease)
        entered.set()
        return release.wait(5)

    def completion(**kwargs):
        calls.append(1)
        if len(calls) == 1:
            clock[0] = 1010.0
            if retry:
                raise litellm.ServiceUnavailableError("test", "test", "test")
        return {"ok": True}

    def execute(_job):
        try:
            clock[0] = 1009.0
            assert entered.wait(1)
            with ThreadPoolExecutor(max_workers=1) as pool, pytest.raises(JobRuntimeExceeded, match="^job_runtime_exceeded$"):
                for _ in range(1 if retry else 2):
                    pool.submit(copy_context().run, _default_completion_fn,
                                model="test", timeout=1, num_retries=1).result()
            assert not leases[0].runtime_exceeded.is_set()
            assert leases[0]._thread.is_alive()
        finally:
            release.set()
        return {"ok": True}

    monkeypatch.setattr(jobs._JobLeaseHeartbeat, "_renew_once", renew)
    monkeypatch.setattr(jobs, "_execute_job_with_principal", execute)
    monkeypatch.setattr(litellm, "completion", completion)
    assert jobs.process_jobs_once(heartbeat_interval_seconds=0.01)
    assert job.status == "completed"
    assert calls == [1]
    assert not leases[0]._thread.is_alive()
    _default_completion_fn(model="test", timeout=1, num_retries=0)
    assert calls == [1, 1]


@pytest.mark.parametrize("detail", [
    'sorry, too many clients already',
    'remaining connection slots are reserved for roles with the SUPERUSER attribute',
    'the database system is in recovery mode',
    'the database system is not yet accepting connections',
])
def test_libpq_connect_failures_are_retryable(detail):
    from app.core.database_errors import is_transient_database_error

    failure = psycopg.OperationalError(
        'connection failed: connection to server at "127.0.0.1", port 5432 failed: FATAL:  ' + detail
    )
    assert failure.sqlstate is None
    assert is_transient_database_error(failure)
    assert is_transient_database_error(OperationalError(None, None, failure))


@pytest.mark.parametrize("reason", ["provider", "ownership_lost", "runtime_exceeded"])
def test_ownership_skip_has_distinct_provider_log(monkeypatch, caplog, reason):
    from app.core.config import get_settings
    from app.providers.litellm_provider import LiteLLMProvider
    from app.providers.llm_call_context import (
        EXCLUDED_SIM_LLM_CALL_CONTEXT, JobOwnershipLost, JobRuntimeExceeded,
        current_job_ownership_lost, current_job_deadline,
    )
    from app.providers.model_catalog import SUPPORTED_MODEL_IDS

    settings = get_settings()
    monkeypatch.setattr(settings, "litellm_base_url", "http://127.0.0.1:1/v1")
    monkeypatch.setattr(settings, "litellm_api_key", "test")
    monkeypatch.setattr(logging.getLogger("aiw.llm"), "disabled", False)
    calls = []

    def completion(**kwargs):
        calls.append(1)
        raise litellm.ServiceUnavailableError("test", "test", "test")

    monkeypatch.setattr(litellm, "completion", completion)
    provider = LiteLLMProvider(agent_type="evaluator", available_models=set(SUPPORTED_MODEL_IDS),
                              completion_fn=_default_completion_fn, max_retries=0)
    blocked = reason != "provider"
    guard = current_job_deadline if reason == "runtime_exceeded" else current_job_ownership_lost
    event = Event()
    if blocked:
        event.set()
    token = guard.set(0.0 if reason == "runtime_exceeded" else event)
    expected_error = {"provider": litellm.ServiceUnavailableError, "ownership_lost": JobOwnershipLost,
                      "runtime_exceeded": JobRuntimeExceeded}[reason]
    try:
        with caplog.at_level(logging.INFO, logger="aiw.llm"), pytest.raises(expected_error):
            provider._invoke("test", context=EXCLUDED_SIM_LLM_CALL_CONTEXT,
                             response_format={"type": "json_object"})
    finally:
        guard.reset(token)
    events = [json.loads(r.message)["event"] for r in caplog.records if r.name == "aiw.llm"]
    assert events.count("llm_call_skipped_ownership_lost") == int(reason == "ownership_lost")
    assert events.count("llm_call_skipped_runtime_exceeded") == int(reason == "runtime_exceeded")
    assert events.count("llm_call_failed") == int(not blocked)
    assert len(calls) == int(not blocked)
