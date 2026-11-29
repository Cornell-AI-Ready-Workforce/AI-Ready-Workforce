import builtins
import json
import logging
import os
import threading
import time
from contextvars import copy_context
from queue import Queue

import pytest
from sqlalchemy.exc import InvalidatePoolError
from threading import Event
from types import SimpleNamespace

from app.providers.litellm_provider import _default_completion_fn
from app.providers.llm_call_context import current_llm_progress
from app.workers import heartbeat
from app.workers import main as workers_main


@pytest.fixture(autouse=True)
def isolate_cadence(monkeypatch):
    monkeypatch.setattr(workers_main, "enqueue_assessment_autorevoke_jobs", lambda: 0)
    monkeypatch.setattr(workers_main, "enqueue_session_timebox_sweep_jobs", lambda: 0)


def _settings(tmp_path):
    return SimpleNamespace(
        telemetry_enabled=False,
        worker_concurrency=1,
        assessment_autorevoke_interval_seconds=3600,
        session_timebox_sweep_interval_seconds=60,
        worker_heartbeat_interval_seconds=0.5,
        worker_poll_interval_seconds=0.01,
        worker_heartbeat_file=str(tmp_path / "hb"),
        worker_heartbeat_file_stale_after_seconds=180.0,
    )


@pytest.fixture
def run_progress_clock(tmp_path, monkeypatch):
    import litellm

    def run(steps, *, concurrency=1, call=None):
        now = 0.0
        stop_event = Event()
        commands = [Queue() for _ in range(concurrency)]
        completed = Queue()
        threads = []
        snapshots = []
        steps = iter(steps)
        settings = _settings(tmp_path)
        settings.worker_concurrency = concurrency
        settings.worker_heartbeat_file_stale_after_seconds = 600

        def completion(**kwargs):
            if now == 800:
                raise TimeoutError("test attempt failed")
            return {}

        def process(**kwargs):
            thread = threading.current_thread()
            threads.append(thread)
            index = int(thread.name.rsplit("-", 1)[1]) - 1
            while commands[index].get(timeout=2) is not None:
                try:
                    if call is None:
                        _default_completion_fn(model="test", timeout=480, num_retries=0)
                    else:
                        call()
                except TimeoutError:
                    pass
                finally:
                    completed.put(index)
            return False

        def touch(path):
            heartbeat.touch_heartbeat_file(path)
            os.utime(path, (now, now))

        def advance(_seconds):
            nonlocal now
            path = tmp_path / "hb"
            snapshots.append((now, path.stat().st_mtime,
                              heartbeat.heartbeat_is_fresh(path, max_age_seconds=600, now=now)))
            step = next(steps, None)
            if step is None:
                stop_event.set()
                for command in commands:
                    command.put(None)
                return
            now, active_slots = step
            for index in active_slots:
                commands[index].put(True)
                assert completed.get(timeout=2) == index

        if call is None:
            monkeypatch.setattr(litellm, "completion", completion)
        monkeypatch.setattr(workers_main, "time", SimpleNamespace(monotonic=lambda: now, sleep=advance))
        monkeypatch.setattr(workers_main, "process_jobs_once", process)
        monkeypatch.setattr(workers_main, "touch_worker_heartbeat", lambda *a, **k: None)
        monkeypatch.setattr(workers_main, "touch_heartbeat_file", touch)
        monkeypatch.setattr(workers_main, "_emit_job_queue_metrics", lambda tenant_id: None)
        try:
            workers_main._run_worker(settings, once=False, stop_event=stop_event)
        finally:
            stop_event.set()
            for command in commands:
                command.put(None)
            for thread in threads:
                thread.join(timeout=2)
                assert not thread.is_alive()
        return snapshots

    return run


@pytest.mark.parametrize("scenario", ["long_job", "stalled", "other_slot_progress"])
def test_worker_liveness_follows_each_slots_provider_progress(run_progress_clock, scenario):
    active = [0, 1] if scenario == "other_slot_progress" else [0]
    steps = [(400, active), (800, active)]
    expected = [(0, 0, True), (400, 400, True), (800, 800, True)]
    if scenario == "long_job":
        steps += [(1001, []), (1200, [0]), (1500, [])]
        expected += [(1001, 1001, True), (1200, 1200, True), (1500, 1500, True)]
    else:
        steps += [(1401, [1] if scenario == "other_slot_progress" else [])]
        expected += [(1401, 800, False)]

    assert run_progress_clock(steps, concurrency=len(active)) == expected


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


def test_configure_worker_logging_installs_handler_once(monkeypatch):
    root_logger = logging.getLogger()
    monkeypatch.setattr(root_logger, "handlers", [])
    monkeypatch.setattr(root_logger, "level", logging.WARNING)

    workers_main.configure_worker_logging()

    assert len(root_logger.handlers) == 1
    assert root_logger.level == logging.INFO

    existing_handler = root_logger.handlers[0]
    monkeypatch.setattr(root_logger, "level", logging.ERROR)
    workers_main.configure_worker_logging()

    assert root_logger.handlers == [existing_handler]
    assert root_logger.level == logging.ERROR


def test_run_worker_logs_worker_started(tmp_path, monkeypatch, caplog):
    settings = _settings(tmp_path)
    monkeypatch.setattr(workers_main, "load_managed_secrets", lambda: None)
    monkeypatch.setattr(workers_main, "get_settings", lambda: settings)
    monkeypatch.setattr(workers_main, "touch_worker_heartbeat", lambda *a, **k: None)
    monkeypatch.setattr(workers_main, "process_jobs_once", lambda *, worker_id, on_database_answered=None: False)

    monkeypatch.setattr(workers_main.logger, "disabled", False)
    with caplog.at_level(logging.INFO, logger="aiw.worker"):
        workers_main.run_worker(once=True)

    started = [
        json.loads(record.message)
        for record in caplog.records
        if json.loads(record.message).get("event") == "worker_started"
    ]
    assert len(started) == 1
    assert started[0]["worker_id"].startswith("worker-")


def test_run_worker_imports_litellm_once_before_taking_jobs(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    events: list[str] = []
    results = iter((True, False))
    original_import = builtins.__import__

    def tracked_import(name, *args, **kwargs):
        module = original_import(name, *args, **kwargs)
        if name == "litellm":
            events.append("litellm_imported")
        return module

    def process_jobs_once(*, worker_id, on_database_answered=None):
        events.append("job_poll")
        assert events[0] == "litellm_imported"
        return next(results)

    monkeypatch.setattr(builtins, "__import__", tracked_import)
    monkeypatch.setattr(workers_main, "load_managed_secrets", lambda: None)
    monkeypatch.setattr(workers_main, "get_settings", lambda: settings)
    monkeypatch.setattr(workers_main, "touch_worker_heartbeat", lambda *a, **k: None)
    monkeypatch.setattr(workers_main, "process_jobs_once", process_jobs_once)

    assert workers_main.run_worker(once=True) == 1
    assert events == ["litellm_imported", "job_poll", "job_poll"]


def test_run_worker_emits_heartbeat_during_blocking_job(tmp_path, monkeypatch):
    touches: list[tuple[float, str | None]] = []
    background_heartbeat_observed = Event()

    def fake_touch_worker_heartbeat(worker_id: str, last_job_id: str | None = None) -> None:
        touches.append((time.monotonic(), last_job_id))
        if len(touches) >= 2:
            background_heartbeat_observed.set()

    def fake_process_jobs_once(*, worker_id: str, before_claim=None, on_database_answered=None) -> bool:
        assert background_heartbeat_observed.wait(timeout=2)
        return False

    settings = _settings(tmp_path)

    monkeypatch.setattr(workers_main, "get_settings", lambda: settings)
    monkeypatch.setattr(workers_main, "touch_worker_heartbeat", fake_touch_worker_heartbeat)
    monkeypatch.setattr(workers_main, "process_jobs_once", fake_process_jobs_once)

    processed = workers_main.run_worker(once=True)

    assert processed == 0
    # Initial + background heartbeat(s) + once-return heartbeat.
    assert len(touches) >= 3


def test_heartbeat_loop_survives_a_failed_write(monkeypatch, caplog):
    stop_event = Event()
    touches = []

    def touch(worker_id):
        touches.append(worker_id)
        if len(touches) == 1:
            raise RuntimeError("private heartbeat error")
        stop_event.set()

    monkeypatch.setattr(workers_main, "touch_worker_heartbeat", touch)
    monkeypatch.setattr(workers_main.logger, "disabled", False)
    with caplog.at_level(logging.WARNING, logger="aiw.worker"):
        workers_main._heartbeat_loop(
            worker_id="heartbeat-test", interval_seconds=0.5, stop_event=stop_event,
        )

    assert touches == ["heartbeat-test", "heartbeat-test"]
    assert [record.getMessage() for record in caplog.records] == [
        "worker heartbeat failed: error_class=RuntimeError",
    ]
    assert "private heartbeat error" not in caplog.text


def test_run_worker_exits_on_main_loop_heartbeat_failure(tmp_path, monkeypatch):
    stop_event = Event()
    failure = RuntimeError("heartbeat implementation defect")
    touches = 0

    def touch(worker_id):
        nonlocal touches
        touches += 1
        if touches > 1:
            raise failure

    monkeypatch.setattr(workers_main, "touch_worker_heartbeat", touch)
    monkeypatch.setattr(workers_main, "process_jobs_once", lambda **kwargs: False)
    monkeypatch.setattr(workers_main, "_emit_job_queue_metrics", lambda tenant_id: None)

    with pytest.raises(RuntimeError) as caught:
        workers_main._run_worker(_settings(tmp_path), once=False, stop_event=stop_event)

    assert caught.value is failure
    assert stop_event.is_set()


@pytest.mark.parametrize("once,has_job", [(False, False), (True, True), (True, False)],
                         ids=["continuous", "once-processed", "once-idle"])
def test_main_loop_heartbeat_retries_transient_failure(tmp_path, monkeypatch, once, has_job):
    settings = _settings(tmp_path)
    stop_event = Event()
    recovered = Event()
    main_thread = threading.current_thread()
    touches = []
    continued = []
    results = iter([True, False] if has_job else [False])

    def touch(worker_id, last_job_id=None):
        if threading.current_thread() is not main_thread:
            return
        touches.append(last_job_id)
        # Startup succeeds; the first write from inside the main loop fails.
        if len(touches) == 2:
            raise InvalidatePoolError()
        if len(touches) == 3:
            recovered.set()

    def process(**kwargs):
        if recovered.is_set():
            continued.append(True)
        return next(results)

    def finish_loop(_seconds):
        continued.append(recovered.is_set())
        stop_event.set()

    monkeypatch.setattr(workers_main, "get_settings", lambda: settings)
    monkeypatch.setattr(workers_main, "touch_worker_heartbeat", touch)
    monkeypatch.setattr(workers_main, "process_jobs_once", process)
    monkeypatch.setattr(workers_main, "_run_worker_slot", lambda **kwargs: stop_event.wait(2))
    monkeypatch.setattr(workers_main, "_emit_job_queue_metrics", lambda tenant_id: None)
    monkeypatch.setattr(workers_main.random, "uniform", lambda *args: 0.001)
    monkeypatch.setattr(workers_main, "time", SimpleNamespace(monotonic=time.monotonic, sleep=finish_loop))

    assert workers_main._run_worker(settings, once=once, stop_event=stop_event) == int(has_job)
    assert recovered.is_set()
    assert touches == ([None, "processed", "processed", None] if has_job else [None, None, None])
    assert continued == ([] if once and not has_job else [True])


def test_run_worker_touches_liveness_heartbeat_file(tmp_path, monkeypatch):
    settings = _settings(tmp_path)

    monkeypatch.setattr(workers_main, "get_settings", lambda: settings)
    monkeypatch.setattr(workers_main, "touch_worker_heartbeat", lambda *a, **k: None)
    monkeypatch.setattr(workers_main, "process_jobs_once", lambda *, worker_id, on_database_answered=None: False)

    workers_main.run_worker(once=True)

    # The loop must leave a fresh liveness file so the container healthCheck
    # (audit #17) can detect a wedged worker.
    assert heartbeat.heartbeat_is_fresh(settings.worker_heartbeat_file, max_age_seconds=30)


def test_run_worker_emits_job_queue_slo_metrics(tmp_path, monkeypatch):
    emitted: list[str] = []
    settings = _settings(tmp_path)
    settings.dedicated_tenant_id = "tenant_dedicated"
    settings.job_queue_metrics_interval_seconds = 60.0

    monkeypatch.setattr(workers_main, "get_settings", lambda: settings)
    monkeypatch.setattr(workers_main, "touch_worker_heartbeat", lambda *a, **k: None)
    monkeypatch.setattr(workers_main, "process_jobs_once", lambda *, worker_id, on_database_answered=None: False)
    monkeypatch.setattr(workers_main, "emit_job_queue_slo_metrics", lambda tenant_id: emitted.append(tenant_id))

    workers_main.run_worker(once=True)

    # The worker publishes the job-queue SLO counts (audit #25) for the
    # dedicated tenant so the CloudWatch alarm has data.
    assert emitted == ["tenant_dedicated"]


def test_run_worker_emits_metrics_without_dedicated_tenant(tmp_path, monkeypatch):
    emitted: list[str] = []
    settings = _settings(tmp_path)  # no dedicated_tenant_id

    monkeypatch.setattr(workers_main, "get_settings", lambda: settings)
    monkeypatch.setattr(workers_main, "touch_worker_heartbeat", lambda *a, **k: None)
    monkeypatch.setattr(workers_main, "process_jobs_once", lambda *, worker_id, on_database_answered=None: False)
    monkeypatch.setattr(workers_main, "emit_job_queue_slo_metrics", lambda tenant_id: emitted.append(tenant_id))

    workers_main.run_worker(once=True)

    assert emitted == [None]


def test_run_worker_runs_concurrency_slots_in_parallel(tmp_path, monkeypatch):
    class SlotCrash(RuntimeError):
        pass

    settings = _settings(tmp_path)
    settings.worker_concurrency = 3
    barrier = threading.Barrier(3, timeout=5)
    barrier_passed = Event()
    call_counts: dict[int, int] = {}
    call_counts_lock = threading.Lock()
    crash = SlotCrash("stop worker")
    errors: list[BaseException] = []

    def fake_process_jobs_once(*, worker_id: str, before_claim=None, on_database_answered=None) -> bool:
        thread_id = threading.get_ident()
        with call_counts_lock:
            call_count = call_counts.get(thread_id, 0) + 1
            call_counts[thread_id] = call_count
        if call_count == 1:
            barrier.wait()
            barrier_passed.set()
            return True
        if call_count == 2:
            return False
        raise crash

    def run() -> None:
        try:
            workers_main._run_worker(settings, once=False)
        except BaseException as exc:  # Surface worker failure.
            errors.append(exc)

    monkeypatch.setattr(workers_main, "load_managed_secrets", lambda: None)
    monkeypatch.setattr(workers_main, "get_settings", lambda: settings)
    monkeypatch.setattr(workers_main, "touch_worker_heartbeat", lambda *a, **k: None)
    monkeypatch.setattr(workers_main, "process_jobs_once", fake_process_jobs_once)

    worker_thread = threading.Thread(target=run)
    worker_thread.start()
    worker_thread.join(timeout=10)

    assert not worker_thread.is_alive()
    assert barrier_passed.is_set()
    assert errors == [crash]


def test_run_worker_liveness_goes_stale_when_one_slot_wedges(tmp_path, monkeypatch):
    class SlotCrash(RuntimeError):
        pass

    settings = _settings(tmp_path)
    settings.worker_concurrency = 2
    settings.worker_heartbeat_file_stale_after_seconds = 0.3
    wedge_started = Event()
    release_wedge = Event()
    crash = SlotCrash("stop worker")
    wedge_thread_id: int | None = None
    assignment_lock = threading.Lock()
    errors: list[BaseException] = []

    def fake_process_jobs_once(*, worker_id: str, before_claim=None, on_database_answered=None) -> bool:
        nonlocal wedge_thread_id
        thread_id = threading.get_ident()
        with assignment_lock:
            if wedge_thread_id is None:
                wedge_thread_id = thread_id
        if thread_id == wedge_thread_id:
            wedge_started.set()
            release_wedge.wait(timeout=5)
            raise crash
        if release_wedge.is_set():
            raise crash
        return False

    def run() -> None:
        try:
            workers_main._run_worker(settings, once=False)
        except BaseException as exc:  # Surface worker failure.
            errors.append(exc)

    monkeypatch.setattr(workers_main, "load_managed_secrets", lambda: None)
    monkeypatch.setattr(workers_main, "get_settings", lambda: settings)
    monkeypatch.setattr(workers_main, "touch_worker_heartbeat", lambda *a, **k: None)
    monkeypatch.setattr(workers_main, "process_jobs_once", fake_process_jobs_once)

    worker_thread = threading.Thread(target=run)
    worker_thread.start()
    try:
        assert wedge_started.wait(timeout=5)
        time.sleep(0.4)
        stale_mtime = (tmp_path / "hb").stat().st_mtime_ns
        time.sleep(0.6)
        assert (tmp_path / "hb").stat().st_mtime_ns == stale_mtime
    finally:
        release_wedge.set()
        worker_thread.join(timeout=10)

    assert not worker_thread.is_alive()
    assert errors == [crash]


def test_run_worker_once_mode_ignores_concurrency(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    settings.worker_concurrency = 4
    results = iter((True, True, False))

    monkeypatch.setattr(workers_main, "load_managed_secrets", lambda: None)
    monkeypatch.setattr(workers_main, "get_settings", lambda: settings)
    monkeypatch.setattr(workers_main, "touch_worker_heartbeat", lambda *a, **k: None)
    monkeypatch.setattr(
        workers_main,
        "process_jobs_once",
        lambda *, worker_id, on_database_answered=None: next(results),
    )

    assert workers_main.run_worker(once=True) == 2


@pytest.mark.parametrize("once", [False, True])
@pytest.mark.parametrize("first_enqueue_fails", [False, True])
@pytest.mark.parametrize("cadence,interval,label", [
    ("assessment_autorevoke", 3600, "assessment autorevoke"),
    ("session_timebox_sweep", 60, "session timebox sweep"),
])
def test_periodic_cadence_enqueues_at_interval(tmp_path, monkeypatch, caplog, once, first_enqueue_fails, cadence, interval, label):
    from datetime import datetime, timedelta, timezone
    from app.db.router import TenantRoutingError

    class StopLoop(RuntimeError):
        pass

    settings = _settings(tmp_path)
    setattr(settings, f"{cadence}_interval_seconds", interval)
    current = datetime(2026, 10, 17, tzinfo=timezone.utc)
    start = current
    enqueues = []
    polls = 0

    class Clock:
        @staticmethod
        def now(tz):
            return current

    def advance(*args, **kwargs):
        nonlocal current, polls
        polls += 1
        if polls == 5:
            raise StopLoop()
        current += timedelta(seconds=min(30, interval / 3) if first_enqueue_fails else interval / 2)
        return True

    def enqueue():
        enqueues.append(current)
        if first_enqueue_fails and len(enqueues) == 1:
            raise TenantRoutingError("unroutable tenant")
        return 0

    monkeypatch.setattr(workers_main, "datetime", Clock)
    monkeypatch.setattr(workers_main, "touch_worker_heartbeat", lambda *a, **k: None)
    monkeypatch.setattr(workers_main, f"enqueue_{cadence}_jobs", enqueue)
    monkeypatch.setattr(workers_main.logger, "disabled", False)
    if once:
        monkeypatch.setattr(workers_main, "process_jobs_once", advance)
    else:
        monkeypatch.setattr(workers_main, "_run_worker_slot", lambda **kwargs: kwargs["stop_event"].wait(5))
        monkeypatch.setattr(workers_main.time, "sleep", advance)
    with pytest.raises(StopLoop):
        workers_main._run_worker(settings, once=once)
    assert polls == 5
    if first_enqueue_fails:
        assert enqueues == [start, start + timedelta(seconds=60)]
        failures = [record for record in caplog.records
                    if record.getMessage().startswith(f"{label} enqueue failed:")]
        assert len(failures) == 1
        assert failures[0].getMessage() == f"{label} enqueue failed: error_class=TenantRoutingError"
        assert failures[0].exc_info is None
    else:
        assert enqueues == [start, start + timedelta(seconds=interval), start + timedelta(seconds=2 * interval)]
