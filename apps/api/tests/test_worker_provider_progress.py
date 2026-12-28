"""Provider progress of one job never refreshes the next job in the same slot."""

import threading
from contextvars import copy_context
from threading import Event
from types import SimpleNamespace

from app.providers.litellm_provider import _default_completion_fn
from app.providers.llm_call_context import current_llm_progress
from app.workers import main as workers_main


def test_finished_jobs_provider_context_cannot_refresh_the_next_job(monkeypatch):
    import litellm

    slot = workers_main._WorkerSlot(last_progress_at=0)
    stop_event = Event()
    previous_context = None
    observed = []
    now = 400

    def process(**kwargs):
        nonlocal previous_context, now
        if previous_context is None:
            previous_context = copy_context()
            return True
        now = 1001
        previous_context.run(_default_completion_fn, model="test", timeout=480, num_retries=0)
        observed.append(slot.last_progress_at)
        stop_event.set()
        return False

    monkeypatch.setattr(litellm, "completion", lambda **kwargs: {})
    monkeypatch.setattr(workers_main, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(workers_main, "process_jobs_once", process)
    workers_main._run_worker_slot(slot=slot, worker_id="test", poll_interval_seconds=0, stop_event=stop_event)

    assert slot.exception is None
    assert observed == [400]
    assert current_llm_progress.get() is None


def test_in_flight_progress_cannot_write_after_the_next_job_starts(monkeypatch):
    slot = workers_main._WorkerSlot(last_progress_at=0)
    stop_event = Event()
    progress_started = Event()
    release_progress = Event()
    hedge = None
    now = 400
    observed = []

    class JobLock:
        def __init__(self):
            self.lock = threading.Lock()

        def __enter__(self):
            # Let the in-flight callback finish when job cleanup needs its lock.
            if threading.current_thread() is not hedge:
                release_progress.set()
            return self.lock.__enter__()

        def __exit__(self, *args):
            return self.lock.__exit__(*args)

    def monotonic():
        if threading.current_thread() is hedge:
            progress_started.set()
            assert release_progress.wait(timeout=2)
        return now

    def process(**kwargs):
        nonlocal hedge, now
        if hedge is None:
            hedge = threading.Thread(target=current_llm_progress.get())
            hedge.start()
            assert progress_started.wait(timeout=2)
            return True
        now = 1001
        # Without the lock, the old callback writes after this job starts.
        release_progress.set()
        hedge.join(timeout=2)
        assert not hedge.is_alive()
        observed.append(slot.last_progress_at)
        stop_event.set()
        return False

    monkeypatch.setattr(workers_main, "Lock", JobLock, raising=False)
    monkeypatch.setattr(workers_main, "time", SimpleNamespace(monotonic=monotonic))
    monkeypatch.setattr(workers_main, "process_jobs_once", process)
    try:
        workers_main._run_worker_slot(slot=slot, worker_id="test", poll_interval_seconds=0, stop_event=stop_event)
    finally:
        release_progress.set()
        if hedge is not None:
            hedge.join(timeout=2)
            assert not hedge.is_alive()

    assert slot.exception is None
    assert observed == [400]
    assert current_llm_progress.get() is None
