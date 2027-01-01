"""Delay actual smoke steps sends, using the engine's existing call-observer seam."""
from __future__ import annotations

import hashlib
import json
import logging
import random
import threading
import time

from scripts.scale_workload import model_delay


def draw_delay(seed, target, dimension, kind, stage, distribution):
    identity = json.dumps([seed, target, dimension, kind, stage], separators=(",", ":"))
    return model_delay(random.Random(hashlib.sha256(identity.encode()).digest()), **distribution)


def structural_floors(calls):
    """The batch review waits for all writers under either schedule. Omit local work and backoff."""
    dimensions = {}
    review_ms = 0.0
    for call in calls:
        if call["stage"] == "review":
            review_ms += call["delay_seconds"] * 1000
            continue
        totals = dimensions.setdefault(call["dimension"], {"judge": 0.0, "card": 0.0})
        totals[call["kind"]] += call["delay_seconds"] * 1000
    barrier = sum(max((row[kind] for row in dimensions.values()), default=0) for kind in ("judge", "card"))
    return {"barrier_ms": barrier + review_ms,
            "per_dimension_ms": max((sum(row.values()) for row in dimensions.values()), default=0) + review_ms}


class ReplayBench:
    def __init__(self, *, seed, distributions, emit=None, monotonic=None, sleep=None):
        self.seed, self.distributions = seed, distributions
        self.emit = emit or (lambda event: logging.getLogger("aiw.scale").info(json.dumps(event)))
        self.monotonic, self.sleep = monotonic or time.monotonic, sleep or time.sleep
        self.lock = threading.Lock()
        self.jobs, self.observed = {}, {}

    def start(self, job, *, replay_target, queue_wait_ms, age_ms):
        with self.lock:
            self.jobs[job.id] = dict(event="scale_score_job", seed=self.seed, job_id=job.id,
                target_id=job.target_id, replay_target=replay_target, attempt=job.attempt_count,
                queue_wait_ms=queue_wait_ms, age_ms=age_ms, start=self.monotonic(), calls=[],
                score_stored_ms=None, feedback_served_ms=None)

    def observe(self, context, dimension, stage, nonce):
        kind = {"steps_judge": "judge", "steps_cards": "card"}[context.purpose]
        with self.lock:
            if context.job_id not in self.jobs:
                raise RuntimeError("scale_score_job_missing")
            self.observed[nonce] = (context.job_id, dimension, kind, stage)

    def send(self, original, transport, body):
        nonce = json.loads(body)["metadata"]["nonce"]
        with self.lock:
            identity = self.observed.pop(nonce, None)
            if identity is None:
                raise RuntimeError("scale_call_context_missing")
            job_id, dimension, kind, stage = identity
            job = self.jobs[job_id]
        delay = draw_delay(self.seed, job["replay_target"], dimension, kind, stage, self.distributions[kind])
        start = self.monotonic()
        try:
            self.sleep(delay)
            return original(transport, body)
        finally:
            call = dict(dimension=dimension, kind=kind, stage=stage, delay_seconds=delay,
                        start_ms=(start - job["start"]) * 1000,
                        end_ms=(self.monotonic() - job["start"]) * 1000)
            with self.lock:
                job["calls"].append(call)
            self.emit(dict(event="scale_steps_call", seed=self.seed, job_id=job_id,
                           replay_target=job["replay_target"], attempt=job["attempt"], **call))

    def mark(self, job_id, milestone):
        with self.lock:
            job = self.jobs[job_id]
            job[f"{milestone}_ms"] = (self.monotonic() - job["start"]) * 1000

    def finish(self, job_id, *, succeeded):
        with self.lock:
            job = self.jobs.pop(job_id)
            job["finished_ms"] = (self.monotonic() - job.pop("start")) * 1000
            job["succeeded"] = succeeded
            job["calls"].sort(key=lambda call: (call["dimension"], call["kind"], call["stage"], call["start_ms"]))
        self.emit(job)


def install_steps_replay(bench):
    """Patch only this load-worker process; smoke answers and all production source stay unchanged."""
    from app.services import steps_scoring, score_job_evaluation
    from app.services.steps_smoke_transport import SmokeStepsTransport
    observe, send = steps_scoring._observe_call, SmokeStepsTransport.send
    persist, serve = score_job_evaluation.persist_score_report, steps_scoring.serve_steps_feedback

    def observed(context, dimension, stage, nonce):
        bench.observe(context, dimension, stage, nonce)
        return observe(context, dimension, stage, nonce)

    def delayed(transport, body):
        return bench.send(send, transport, body)

    def stored(job, *args, **kwargs):
        result = persist(job, *args, **kwargs)
        bench.mark(job.id, "score_stored")
        return result

    def served(job, *args, **kwargs):
        result = serve(job, *args, **kwargs)
        bench.mark(job.id, "feedback_served")
        return result

    steps_scoring._observe_call = observed
    SmokeStepsTransport.send = delayed
    score_job_evaluation.persist_score_report = stored
    steps_scoring.serve_steps_feedback = served
