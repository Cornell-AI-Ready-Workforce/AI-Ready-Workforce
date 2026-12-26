"""Worker startup validation and process-wide discovery cadence."""

from queue import Queue
from threading import Event
from types import SimpleNamespace

import psycopg
import pytest

from app.core.config import Settings
from app.services import job_dispatch
from app.workers import main as worker


@pytest.mark.parametrize(("concurrency", "expected"), [(1, 0), (2, 1), (3, 1), (4, 2), (8, 2)])
def test_worker_slot_defaults_follow_concurrency(monkeypatch, concurrency, expected):
    monkeypatch.setenv("AIW_WORKER_CONCURRENCY", str(concurrency))
    monkeypatch.delenv("AIW_WORKER_INTERACTIVE_SLOTS", raising=False)

    assert Settings().worker_interactive_slots == expected


@pytest.mark.parametrize(("concurrency", "reserved", "expected"), [(1, 2, 0), (2, 0, 0), (3, 2, 2), (4, 3, 3)])
def test_worker_honors_explicit_reservation_when_concurrency_allows_it(monkeypatch, concurrency, reserved, expected):
    monkeypatch.setenv("AIW_WORKER_CONCURRENCY", str(concurrency))
    monkeypatch.setenv("AIW_WORKER_INTERACTIVE_SLOTS", str(reserved))

    assert Settings().worker_interactive_slots == expected


@pytest.mark.parametrize("concurrency", [1, 8])
def test_worker_startup_rejects_negative_reservation(monkeypatch, concurrency):
    monkeypatch.setenv("AIW_WORKER_CONCURRENCY", str(concurrency))
    monkeypatch.setenv("AIW_WORKER_INTERACTIVE_SLOTS", "-1")

    with pytest.raises(ValueError, match="AIW_WORKER_INTERACTIVE_SLOTS.*nonnegative"):
        Settings()


@pytest.mark.parametrize(("concurrency", "reserved"), [(2, 2), (8, 8), (8, 9)])
def test_worker_startup_rejects_reservation_at_or_above_concurrency(monkeypatch, concurrency, reserved):
    monkeypatch.setenv("AIW_WORKER_CONCURRENCY", str(concurrency))
    monkeypatch.setenv("AIW_WORKER_INTERACTIVE_SLOTS", str(reserved))

    with pytest.raises(ValueError, match="AIW_WORKER_INTERACTIVE_SLOTS.*AIW_WORKER_CONCURRENCY"):
        Settings()


@pytest.fixture
def poll_clock(monkeypatch):
    clock = SimpleNamespace(now=0.0, monotonic=lambda: clock.now)
    monkeypatch.setattr(worker, "time", clock)
    monkeypatch.setattr(job_dispatch, "monotonic", clock.monotonic)
    return clock


@pytest.mark.parametrize("concurrency", [1, 8])
def test_idle_slots_share_one_discovery_per_interval(tmp_path, monkeypatch, poll_clock, concurrency):
    settings = Settings(
        worker_concurrency=concurrency, worker_poll_interval_seconds=1.0,
        worker_heartbeat_file=str(tmp_path / "heartbeat"),
    )
    for name in ("touch_worker_heartbeat", "_heartbeat_loop", "_emit_job_queue_metrics",
                 "enqueue_assessment_autorevoke_jobs", "enqueue_session_timebox_sweep_jobs"):
        monkeypatch.setattr(worker, name, lambda *args, **kwargs: None)

    stop = Event()
    waiting = Queue()
    discovery_calls = []

    def discover():
        discovery_calls.append(poll_clock.now)
        return []

    def wait_until_released(_delay):
        resume = Event()
        waiting.put(resume)
        assert resume.wait(timeout=10), "poll clock did not release the idle slot"
        return stop.is_set()

    def tick(interval):
        # Every slot gets to poll at the same time before the clock advances.
        sleepers = [waiting.get(timeout=10) for _ in range(concurrency + (concurrency > 1))]
        poll_clock.now += interval
        if poll_clock.now == 5:
            stop.set()
        for resume in sleepers:
            resume.set()

    monkeypatch.setattr(job_dispatch, "list_tenants_with_pending_jobs", discover)
    monkeypatch.setattr(stop, "wait", wait_until_released)
    poll_clock.sleep = tick

    assert worker._run_worker(settings, once=False, stop_event=stop) == 0
    assert discovery_calls == [0, 1, 2, 3, 4]


def test_slot_that_reads_a_cached_poll_wakes_at_its_deadline(monkeypatch, poll_clock):
    discovery = job_dispatch.TenantDiscovery(poll_interval_seconds=1.0)
    # The tenant queues a job at t=0.875, after this snapshot but before its deadline.
    monkeypatch.setattr(job_dispatch, "list_tenants_with_pending_jobs",
                        lambda: ["new-work"] if poll_clock.now >= 0.875 else [])
    discovery.read()
    poll_clock.now = 0.75

    stop = Event()
    claim_times = []

    def wait(delay):
        if not stop.is_set():
            assert delay > 0, "the idle slot must wait for the next discovery"
            poll_clock.now += delay
        return stop.is_set()

    def before_claim(tenant):
        assert tenant == "new-work"
        claim_times.append(poll_clock.now)
        stop.set()
        return False

    monkeypatch.setattr(stop, "wait", wait)
    slot = worker._WorkerSlot()
    worker._run_worker_slot(
        slot=slot, worker_id="deadline-test", poll_interval_seconds=1.0, stop_event=stop,
        before_claim=before_claim, discovery=discovery,
    )
    assert slot.exception is None
    assert claim_times == [1.0]


def test_failed_discovery_reaches_each_slots_retry_and_refreshes(monkeypatch, poll_clock):
    discovery = job_dispatch.TenantDiscovery(poll_interval_seconds=1.0)
    query_times = []

    def discover():
        query_times.append(poll_clock.now)
        if len(query_times) == 1:
            raise psycopg.OperationalError("server closed the connection unexpectedly")
        return ["recovered"]

    monkeypatch.setattr(job_dispatch, "list_tenants_with_pending_jobs", discover)
    for job_types in (None, frozenset({"feedback_chat_reply"})):
        dispatch = job_dispatch.SlotDispatch(discovery, job_types)
        stop = Event()
        monkeypatch.setattr(stop, "wait", lambda _delay: stop.set())

        # The retry path stops at backoff. Returning an empty result bypasses it.
        assert worker._retry_database_operation(dispatch.list_tenants, operation="dispatch", stop_event=stop) is None
        assert stop.is_set()
        poll_clock.now += 0.25

    assert query_times == [0.0]
    poll_clock.now = 1.0
    assert worker._retry_database_operation(
        dispatch.list_tenants, operation="dispatch", stop_event=Event(),
    ) == ("recovered",)
    assert query_times == [0.0, 1.0]
