"""A superseded attempt's provider progress moves only its own in-memory slot (W2b P7)."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

from helpers import ensure_job_run

from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.providers.llm_call_context import current_llm_progress
from app.workers import main as workers_main


def _lease(job_id):
    with SessionLocal() as db:
        row = db.get(JobRunModel, job_id)
        return row.attempt_count, row.lease_owner, row.lease_expires_at, row.updated_at


def test_a_superseded_attempts_progress_does_not_touch_the_newer_attempt(client, monkeypatch):
    # Attempt 2 on worker "new" owns the job; attempt 1 on worker "old" was reclaimed but still runs a call.
    job_id = ensure_job_run(uuid4(), attempt_count=2)
    with SessionLocal.begin() as db:
        row = db.get(JobRunModel, job_id)
        row.lease_owner, row.lease_expires_at = "w-new", datetime.now(timezone.utc) + timedelta(seconds=60)
    before = _lease(job_id)
    now = 100.0
    slots = {name: workers_main._WorkerSlot(last_progress_at=0) for name in ("old", "new")}
    started = {name: threading.Event() for name in slots}
    callbacks, release, stop = {}, threading.Event(), threading.Event()

    def process(**_kwargs):
        name = threading.current_thread().name
        callbacks[name] = current_llm_progress.get()
        started[name].set()
        assert release.wait(timeout=2)
        stop.set()
        return False

    monkeypatch.setattr(workers_main, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(workers_main, "process_jobs_once", process)
    threads = [threading.Thread(name=name, target=workers_main._run_worker_slot, kwargs=dict(
        slot=slot, worker_id=f"w-{name}", poll_interval_seconds=0.01, stop_event=stop)) for name, slot in slots.items()]
    for thread in threads:
        thread.start()
    try:
        assert all(event.wait(timeout=2) for event in started.values())
        now = 500.0
        callbacks["old"]()  # A provider call of the superseded attempt ends.
        assert (slots["old"].last_progress_at, slots["new"].last_progress_at) == (500.0, 100.0)
        assert _lease(job_id) == before
    finally:
        release.set()
        stop.set()
        for thread in threads:
            thread.join(timeout=2)
    assert not any(thread.is_alive() for thread in threads)
