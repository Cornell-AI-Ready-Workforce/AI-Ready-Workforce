"""Synthetic model occupancy and queue evidence in real worker slots (#406)."""
from dataclasses import replace
from datetime import datetime, timezone
import argparse
import json
import logging
import os
from pathlib import Path
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.scale_workload import configure, install_provider
from scripts.scale_replay import ReplayBench, install_steps_replay
from scripts.scale_replay_inputs import add_delay_options, delay_distributions, resolve_target


def install_worker(*, distributions, seed=406):
    from app.services import jobs
    install_provider(None, seed=seed, worker_delays=distributions["worker"])
    bench = ReplayBench(seed=seed, distributions=distributions)
    install_steps_replay(bench)
    logger = logging.getLogger("aiw.scale")
    worker = f"{os.environ.get('HOSTNAME', 'local')}:{os.getpid()}"
    lock, slots = threading.Lock(), 0
    queue = threading.local()
    original_queue_wait = jobs.record_queue_wait

    def record_queue_wait(**kwargs):
        queue.wait_ms = max(0, (kwargs["claimed_at"] - kwargs["ready_at"]).total_seconds() * 1000)
        logger.info(json.dumps({"event": "scale_queue_wait", "job_type": kwargs["job_type"],
                               "queue_wait_ms": queue.wait_ms}))
        return original_queue_wait(**kwargs)

    def measured(handler):
        def execute(job):
            nonlocal slots
            begun, succeeded = False, False
            with lock:
                slots += 1
                logger.info(json.dumps({"event": "scale_worker_slots", "worker": worker,
                                       "timestamp": time.time(), "slots_in_use": slots}))
            try:
                if job.job_type == "score":
                    target = resolve_target(job)
                    bench.start(job, replay_target=target, queue_wait_ms=getattr(queue, "wait_ms", None),
                                age_ms=max(0, (datetime.now(timezone.utc) - job.created_at).total_seconds() * 1000))
                    begun = True
                result = handler(job)
                succeeded = True
                return result
            finally:
                if begun:
                    bench.finish(job.id, succeeded=succeeded)
                with lock:
                    slots -= 1
                    logger.info(json.dumps({"event": "scale_worker_slots", "worker": worker,
                                           "timestamp": time.time(), "slots_in_use": slots}))
        return execute

    jobs.record_queue_wait = record_queue_wait
    jobs.JOB_TYPES = {name: replace(spec, run=measured(spec.run)) for name, spec in jobs.JOB_TYPES.items()}
    return bench


if __name__ in {"__main__", "__mp_main__"}:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=406)
    add_delay_options(parser)
    args = parser.parse_args()
    try:
        distributions = delay_distributions(args)
    except ValueError as exc:
        parser.error(str(exc))
    configure(os.environ["AIW_DATABASE_URL"])
    install_worker(seed=args.seed, distributions=distributions)
    if __name__ == "__main__":
        from app.workers.main import run_worker
        raise SystemExit(run_worker())
