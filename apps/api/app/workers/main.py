from __future__ import annotations

import argparse
import json
import logging
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from threading import Event, Lock, Thread
from typing import Callable
from uuid import uuid4

from psycopg import OperationalError as PsycopgOperationalError
from sqlalchemy.exc import DBAPIError, DisconnectionError, TimeoutError as PoolTimeoutError

from app.core.config import get_settings
from app.core.database_errors import is_transient_database_error
from app.core.exception_logging import install_exception_logging, install_uncaught_exception_hooks
from app.core.secrets import load_managed_secrets
from app.core.telemetry import TelemetryRuntime
from app.providers.llm_call_context import current_llm_progress
from app.services.assessment_autorevoke import enqueue_assessment_autorevoke_jobs
from app.services.job_claim import INTERACTIVE_JOB_TYPE, MODEL_FREE_JOB_TYPES
from app.services.job_dispatch import SlotDispatch, TenantDiscovery, current_slot_dispatch
from app.services.job_errors import job_error_detail
from app.services.job_queue_metrics import emit_job_queue_slo_metrics
from app.services.jobs import process_jobs_once
from app.services.session_timebox_sweep import enqueue_session_timebox_sweep_jobs
from app.services.workers import touch_worker_heartbeat
from app.workers.heartbeat import heartbeat_file_path, touch_heartbeat_file

logger = logging.getLogger("aiw.worker")


@dataclass
class _WorkerSlot:
    last_progress_at: float = field(default_factory=time.monotonic)
    last_database_answered_at: float | None = None
    thread: Thread | None = None
    exception: BaseException | None = None

    def mark_database_answered(self) -> None:
        self.last_database_answered_at = time.monotonic()


def configure_worker_logging() -> None:
    install_exception_logging(job_error_detail)
    install_uncaught_exception_hooks()
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO)


def _retry_database_operation[T](
    call: Callable[[], T], *, operation: str, stop_event: Event, slot: _WorkerSlot | None = None,
) -> T | None:
    delay = 1.0
    failure_started_at: float | None = None
    failure_timeout = float(get_settings().worker_heartbeat_file_stale_after_seconds)
    while not stop_event.is_set():
        attempt_started_at = time.monotonic()
        if slot is not None:
            slot.last_progress_at = attempt_started_at
        try:
            return call()
        except (DBAPIError, PsycopgOperationalError, DisconnectionError, PoolTimeoutError) as exc:
            if not is_transient_database_error(exc):
                raise
            now = time.monotonic()
            # A committed claim proves recovery during this attempt. Elapsed
            # time alone cannot distinguish a long job from a slow connect failure.
            if failure_started_at is None or (
                slot is not None and slot.last_database_answered_at is not None
                and slot.last_database_answered_at > attempt_started_at
            ):
                failure_started_at = now
                delay = 1.0
            remaining = failure_timeout - (now - failure_started_at)
            if remaining <= 0:
                raise
            wait_seconds = min(remaining, random.uniform(delay / 2, delay))
            logger.warning(json.dumps({
                "event": "worker_database_retry", "operation": operation,
                "error_detail": job_error_detail(exc), "backoff_seconds": wait_seconds,
            }))
            stop_event.wait(wait_seconds)
            delay = min(30.0, delay * 2)
    return None


def _heartbeat_loop(*, worker_id: str, interval_seconds: float, stop_event: Event) -> None:
    interval = max(0.5, interval_seconds)
    while not stop_event.wait(interval):
        try:
            touch_worker_heartbeat(worker_id)
        except Exception as exc:
            logger.warning("worker heartbeat failed: %s", job_error_detail(exc), exc_info=True)


def _emit_job_queue_metrics(tenant_id: str | None) -> None:
    # Best-effort telemetry; a CloudWatch hiccup must never wedge the job loop.
    try:
        emit_job_queue_slo_metrics(tenant_id)
    except Exception as exc:
        logger.warning("job-queue SLO metric emission failed: %s", job_error_detail(exc), exc_info=True)


def _enqueue_assessment_autorevoke_jobs(interval_seconds: float) -> datetime:
    try:
        enqueue_assessment_autorevoke_jobs()
    except Exception as exc:
        logger.warning("assessment autorevoke enqueue failed: %s", job_error_detail(exc), exc_info=True)
        interval_seconds = 60.0
    return datetime.now(timezone.utc) + timedelta(seconds=interval_seconds)


def _enqueue_session_timebox_sweep_jobs(interval_seconds: float) -> datetime:
    try:
        enqueue_session_timebox_sweep_jobs()
    except Exception as exc:
        logger.warning("session timebox sweep enqueue failed: %s", job_error_detail(exc), exc_info=True)
        interval_seconds = min(interval_seconds, 60.0)
    return datetime.now(timezone.utc) + timedelta(seconds=interval_seconds)


def _run_worker_slot(
    *,
    slot: _WorkerSlot,
    worker_id: str,
    poll_interval_seconds: float,
    stop_event: Event,
    before_claim: Callable[[str], bool] | None = None,
    discovery: TenantDiscovery | None = None,
    job_types: frozenset[str] | None = None,
) -> None:
    def run_job():
        progress_lock = Lock()
        running = True

        def progress():
            with progress_lock:
                if running:
                    slot.last_progress_at = time.monotonic()

        token = current_llm_progress.set(progress)
        try:
            return process_jobs_once(
                worker_id=worker_id, before_claim=before_claim, on_database_answered=slot.mark_database_answered,
            )
        finally:
            # A losing hedge can finish after this job has returned.
            with progress_lock:
                running = False
            current_llm_progress.reset(token)

    dispatch = SlotDispatch(discovery or TenantDiscovery(poll_interval_seconds), job_types)
    dispatch_token = current_slot_dispatch.set(dispatch)
    try:
        while not stop_event.is_set():
            did_work = _retry_database_operation(
                run_job, operation="dispatch", stop_event=stop_event, slot=slot,
            )
            slot.last_progress_at = time.monotonic()
            if not did_work:
                # Use the snapshot this slot read. A peer may already have refreshed it.
                delay = poll_interval_seconds
                if dispatch.next_poll_at is not None:
                    delay = max(0.0, dispatch.next_poll_at - time.monotonic())
                stop_event.wait(delay)
    except BaseException as exc:  # The worker loop re-raises this slot failure.
        slot.exception = exc
        logger.error(
            json.dumps({"event": "worker_slot_crashed", "worker_id": worker_id,
                        "error_detail": job_error_detail(exc)}),
        )
    finally:
        current_slot_dispatch.reset(dispatch_token)


def run_worker(once: bool = False) -> int:
    configure_worker_logging()
    load_managed_secrets()
    if not once:
        from app.workers.supervisor import supervise_worker

        return supervise_worker()
    settings = get_settings()
    from app.providers.litellm_keepalive import install_litellm_keepalive

    install_litellm_keepalive()

    with TelemetryRuntime(settings, service_name="aiw-worker"):
        return _run_worker(settings, once=once)


def _run_worker(settings, *, once: bool, worker_id: str | None = None, stop_event=None, before_claim=None) -> int:
    worker_id = worker_id or f"worker-{uuid4().hex[:8]}"
    concurrency = int(settings.worker_concurrency)
    interactive_slots = getattr(settings, "worker_interactive_slots", 0)
    logger.info(
        json.dumps(
            {
                "event": "worker_started",
                "worker_id": worker_id,
                "concurrency": concurrency,
            }
        )
    )
    processed = 0
    heartbeat_interval = max(0.5, float(settings.worker_heartbeat_interval_seconds))
    next_heartbeat = datetime.now(timezone.utc)
    stop_event = stop_event if stop_event is not None else Event()
    slots: list[_WorkerSlot] = []
    # Bounded slot progress keeps the container healthy.
    liveness_file = heartbeat_file_path(settings)
    touch_heartbeat_file(liveness_file)
    _retry_database_operation(
        lambda: touch_worker_heartbeat(worker_id), operation="heartbeat", stop_event=stop_event,
    )
    # Publish every dispatch tenant, retaining dedicated-tenant idle metrics.
    # CloudWatch emission is disabled in dev inside emit_job_queue_slo_metrics.
    metrics_tenant = getattr(settings, "dedicated_tenant_id", None)
    metrics_interval = max(5.0, float(getattr(settings, "job_queue_metrics_interval_seconds", 60.0)))
    next_metrics = datetime.now(timezone.utc)
    autorevoke_interval = float(settings.assessment_autorevoke_interval_seconds)
    next_autorevoke = datetime.now(timezone.utc)
    timebox_interval = float(settings.session_timebox_sweep_interval_seconds)
    next_timebox = datetime.now(timezone.utc)
    heartbeat_thread = Thread(
        target=_heartbeat_loop,
        kwargs={"worker_id": worker_id, "interval_seconds": heartbeat_interval, "stop_event": stop_event},
        daemon=True,
    )
    heartbeat_thread.start()

    try:
        if once:
            # --once is intentionally serial; configured concurrency is ignored.
            slot = _WorkerSlot()
            while not stop_event.is_set():
                touch_heartbeat_file(liveness_file)
                if datetime.now(timezone.utc) >= next_metrics:
                    _emit_job_queue_metrics(metrics_tenant)
                    next_metrics = datetime.now(timezone.utc) + timedelta(seconds=metrics_interval)
                if datetime.now(timezone.utc) >= next_autorevoke:
                    next_autorevoke = _enqueue_assessment_autorevoke_jobs(autorevoke_interval)
                if datetime.now(timezone.utc) >= next_timebox:
                    next_timebox = _enqueue_session_timebox_sweep_jobs(timebox_interval)
                did_work = _retry_database_operation(
                    lambda: process_jobs_once(worker_id=worker_id, on_database_answered=slot.mark_database_answered),
                    operation="dispatch", stop_event=stop_event, slot=slot,
                )
                if did_work:
                    processed += 1
                    if datetime.now(timezone.utc) >= next_heartbeat:
                        _retry_database_operation(
                            lambda: touch_worker_heartbeat(worker_id, last_job_id="processed"),
                            operation="heartbeat", stop_event=stop_event,
                        )
                        next_heartbeat = datetime.now(timezone.utc) + timedelta(seconds=heartbeat_interval)
                    continue

                _retry_database_operation(
                    lambda: touch_worker_heartbeat(worker_id), operation="heartbeat", stop_event=stop_event,
                )
                return processed
            return processed

        discovery = TenantDiscovery(settings.worker_poll_interval_seconds)
        slot_started_at = time.monotonic()
        slot_job_types: list[frozenset[str] | None] = [frozenset({INTERACTIVE_JOB_TYPE})] * interactive_slots
        slot_job_types += [None] * (concurrency - interactive_slots)
        if concurrency > 1:
            # An extra slot, so the model work keeps its configured concurrency.
            slot_job_types.append(MODEL_FREE_JOB_TYPES)
        slots = [_WorkerSlot(last_progress_at=slot_started_at) for _ in slot_job_types]
        for index, (slot, job_types) in enumerate(zip(slots, slot_job_types), start=1):
            slot.thread = Thread(
                target=_run_worker_slot,
                kwargs={
                    "slot": slot,
                    "worker_id": worker_id,
                    "poll_interval_seconds": settings.worker_poll_interval_seconds,
                    "stop_event": stop_event,
                    "before_claim": before_claim,
                    "discovery": discovery,
                    "job_types": job_types,
                },
                name=f"worker-slot-{index}",
                daemon=True,
            )
            slot.thread.start()

        while not stop_event.is_set():
            crashed_slot = next(
                (slot for slot in slots if slot.thread is not None and not slot.thread.is_alive()),
                None,
            )
            if crashed_slot is not None:
                # SIGTERM can stop a slot after the loop's stop-event check.
                if stop_event.is_set():
                    break
                if crashed_slot.exception is None:
                    raise RuntimeError("worker slot stopped without an exception")
                raise crashed_slot.exception

            now_monotonic = time.monotonic()
            stale_after = settings.worker_heartbeat_file_stale_after_seconds
            if all(now_monotonic - slot.last_progress_at < stale_after for slot in slots):
                touch_heartbeat_file(liveness_file)
            if datetime.now(timezone.utc) >= next_metrics:
                _emit_job_queue_metrics(metrics_tenant)
                next_metrics = datetime.now(timezone.utc) + timedelta(seconds=metrics_interval)
            if datetime.now(timezone.utc) >= next_autorevoke:
                next_autorevoke = _enqueue_assessment_autorevoke_jobs(autorevoke_interval)
            if datetime.now(timezone.utc) >= next_timebox:
                next_timebox = _enqueue_session_timebox_sweep_jobs(timebox_interval)
            if datetime.now(timezone.utc) >= next_heartbeat:
                _retry_database_operation(
                    lambda: touch_worker_heartbeat(worker_id), operation="heartbeat", stop_event=stop_event,
                )
                next_heartbeat = datetime.now(timezone.utc) + timedelta(seconds=heartbeat_interval)
            time.sleep(settings.worker_poll_interval_seconds)
    finally:
        draining = stop_event.is_set()
        stop_event.set()
        heartbeat_thread.join(timeout=max(1.0, heartbeat_interval + 0.5))
        # The supervisor bounds this drain and kills the child before requeueing.
        if draining:
            for slot in slots:
                if slot.thread is not None:
                    slot.thread.join()
    return processed


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check-runtime-role", action="store_true", help="Check the deployed database role before work.")
    args = parser.parse_args()
    configure_worker_logging()
    if args.check_runtime_role:
        from app.core.startup_probe import StartupProbeError, run_startup_probe
        from app.db.session import engine

        try:
            run_startup_probe(engine)
        except StartupProbeError as exc:
            logger.error(json.dumps({"event": "startup_probe_failed", "error": str(exc)}))
            raise SystemExit(str(exc)) from exc
        engine.dispose()
    return run_worker(once=False)


if __name__ == "__main__":
    raise SystemExit(main())
