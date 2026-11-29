"""Runtime and recovery regressions runnable with pytest --noconftest."""

from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock

import psycopg
import pytest

from app.core.config import Settings
from app.providers.contracts import LONG_REASONING_TIMEOUT_SECONDS
from app.workers import main as worker


@pytest.mark.parametrize("operation", ["dispatch", "heartbeat"])
def test_slow_connection_timeouts_exhaust_database_failure_window(monkeypatch, operation):
    clock = [0.0]
    calls = []
    stop = MagicMock(spec=Event)
    stop.is_set.return_value = False
    stop.wait.side_effect = lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    monkeypatch.setattr(worker, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(worker, "get_settings", lambda: SimpleNamespace(
        worker_heartbeat_file_stale_after_seconds=600, database_statement_timeout_ms=30_000,
    ))
    monkeypatch.setattr(worker.random, "uniform", lambda *args: 1)
    slot = worker._WorkerSlot() if operation == "dispatch" else None
    if slot is not None:
        slot.last_database_answered_at = -1.0  # A prior job cannot reset this outage.

    def connect():
        calls.append(1)
        clock[0] += 130
        # Bound the broken implementation too, so the regression cannot hang.
        if len(calls) == 10:
            return True
        raise psycopg.errors.ConnectionTimeout("connection timeout expired")

    with pytest.raises(psycopg.errors.ConnectionTimeout):
        worker._retry_database_operation(connect, operation=operation, stop_event=stop, slot=slot)
    assert len(calls) == 6
    assert 600 <= clock[0] - 130 < 600 + 130


def test_default_health_window_exceeds_each_provider_timeout():
    defaults = Settings.model_fields
    assert defaults["worker_heartbeat_file_stale_after_seconds"].default > max(
        LONG_REASONING_TIMEOUT_SECONDS,
        defaults["provider_request_timeout_seconds"].default,
        defaults["generation_request_timeout_seconds"].default,
    )


def test_long_dispatch_restarts_database_failure_window(monkeypatch):
    clock = [0.0]
    calls = []
    slot = worker._WorkerSlot()
    stop = MagicMock(spec=Event)
    stop.is_set.return_value = False
    stop.wait.side_effect = lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    monkeypatch.setattr(worker, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(worker, "get_settings", lambda: SimpleNamespace(
        worker_heartbeat_file_stale_after_seconds=600, database_statement_timeout_ms=30_000,
    ))
    monkeypatch.setattr(worker.random, "uniform", lambda low, high: high)

    def dispatch(*, worker_id, before_claim, on_database_answered):
        calls.append(1)
        if len(calls) == 2:
            # The retry claimed and ran a job, then finalization lost its connection.
            clock[0] += 1
            on_database_answered()
            clock[0] += 659
        if len(calls) <= 2:
            raise psycopg.OperationalError("server closed the connection unexpectedly")
        stop.is_set.return_value = True
        return True

    monkeypatch.setattr(worker, "process_jobs_once", dispatch)
    worker._run_worker_slot(slot=slot, worker_id="test", poll_interval_seconds=0.01, stop_event=stop)
    assert slot.exception is None
    assert len(calls) == 3
    assert [call.args[0] for call in stop.wait.call_args_list] == [1, 1]
