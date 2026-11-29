"""Stop job threads before refunding their claims during an ECS shutdown."""

from __future__ import annotations

import logging
import multiprocessing
import signal
import time
from threading import Lock
from uuid import uuid4

logger = logging.getLogger("aiw.worker")

# ECS stopTimeout is 120 seconds. Reserve time for process exit and lease writes.
DRAIN_SECONDS = 90.0
RELEASE_SECONDS = 20.0


def _run_child(worker_id, stop_event, tenants_connection) -> None:
    from app.core.config import get_settings
    from app.core.secrets import load_managed_secrets
    from app.core.telemetry import TelemetryRuntime
    from app.workers.main import _run_worker, configure_worker_logging

    # The supervisor owns SIGTERM, including process-group delivery by local tools.
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    configure_worker_logging()
    try:
        load_managed_secrets()
        settings = get_settings()
        from app.providers.litellm_keepalive import install_litellm_keepalive

        install_litellm_keepalive()

        reported_tenants: set[str] = set()
        claim_lock = Lock()

        def before_claim(tenant_id: str) -> bool:
            with claim_lock:
                if stop_event.is_set():
                    return False
                if tenant_id not in reported_tenants:
                    # Synchronous IPC must finish before a claim can commit. A killed
                    # child cannot strand an unreported tenant in a Queue feeder.
                    tenants_connection.send(tenant_id)
                    reported_tenants.add(tenant_id)
                return not stop_event.is_set()

        with TelemetryRuntime(settings, service_name="aiw-worker"):
            _run_worker(settings, once=False, worker_id=worker_id, stop_event=stop_event, before_claim=before_claim)
    except BaseException:  # Multiprocessing would otherwise print raw exception text.
        logger.exception("worker_child_crashed")
        raise SystemExit(1) from None


def _release_claims(worker_id: str, tenant_ids: set[str]) -> None:
    from app.services.jobs import release_worker_jobs
    from app.workers.main import configure_worker_logging

    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    configure_worker_logging()
    try:
        for tenant_id in tenant_ids:
            release_worker_jobs(tenant_id=tenant_id, worker_id=worker_id)
    except BaseException:  # Multiprocessing would otherwise print raw exception text.
        logger.exception("worker_release_claims_failed")
        raise SystemExit(1) from None


def supervise_worker() -> int:
    context = multiprocessing.get_context("spawn")
    stop_event = context.Event()
    receive_tenants, send_tenants = context.Pipe(duplex=False)
    worker_id = f"worker-{uuid4().hex[:8]}"
    child = context.Process(target=_run_child, args=(worker_id, stop_event, send_tenants))
    deadline: float | None = None
    tenant_ids: set[str] = set()

    def request_shutdown(_signum, _frame):
        nonlocal deadline
        if deadline is None:
            deadline = time.monotonic() + DRAIN_SECONDS
            stop_event.set()

    previous_handler = signal.signal(signal.SIGTERM, request_shutdown)
    cleanup = None
    try:
        child.start()
        send_tenants.close()
        while child.is_alive():
            if receive_tenants.poll(0.05):
                try:
                    tenant_ids.add(receive_tenants.recv())
                except EOFError:
                    child.join(timeout=0.05)
            if deadline is not None and time.monotonic() >= deadline:
                child.kill()
                break
        child.join(timeout=2)
        if child.is_alive():
            logger.error("worker did not stop; leases were not released")
            return 1
        if deadline is None:
            return child.exitcode or 0
        # Drain reports sent just before the child exited or was killed.
        while receive_tenants.poll():
            try:
                tenant_ids.add(receive_tenants.recv())
            except EOFError:
                break
        cleanup = context.Process(target=_release_claims, args=(worker_id, tenant_ids))
        cleanup.start()
        cleanup.join(timeout=RELEASE_SECONDS)
        if cleanup.is_alive():
            cleanup.kill()
            cleanup.join(timeout=2)
            logger.error("worker lease release exceeded shutdown deadline")
            return 1
        return cleanup.exitcode or 0
    finally:
        if child.is_alive():
            child.kill()
            child.join(timeout=2)
        if cleanup is not None and cleanup.is_alive():
            cleanup.kill()
            cleanup.join(timeout=2)
        receive_tenants.close()
        send_tenants.close()
        signal.signal(signal.SIGTERM, previous_handler)
