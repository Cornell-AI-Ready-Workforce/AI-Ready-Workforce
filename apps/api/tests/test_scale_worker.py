"""Synthetic scoring must occupy real worker slots and preserve queue evidence."""
from dataclasses import replace
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest


@pytest.fixture
def distributions():
    import argparse
    from scripts.scale_replay_inputs import add_delay_options, delay_distributions
    parser = argparse.ArgumentParser()
    add_delay_options(parser)
    return delay_distributions(parser.parse_args([]))


@pytest.fixture
def worker_patches(monkeypatch):
    from app.services import jobs, steps_scoring, score_job_evaluation
    from app.services.steps_smoke_transport import SmokeStepsTransport
    from app.providers import registry
    from scripts import scale_worker
    for module, names in ((jobs, ("JOB_TYPES", "record_queue_wait")),
                          (steps_scoring, ("_observe_call", "serve_steps_feedback")),
                          (score_job_evaluation, ("persist_score_report",)),
                          (SmokeStepsTransport, ("send",)), (registry, ("SmokeProvider",))):
        for name in names:
            monkeypatch.setattr(module, name, getattr(module, name))
    monkeypatch.setattr(scale_worker, "resolve_target", lambda job: job.target_id)


def model_calls(job):
    from app.services import steps_scoring
    from app.services.steps_smoke_transport import SmokeStepsTransport
    from app.providers.llm_call_context import LLMCallContext
    from app.services.steps_transport import JUDGE_DIMENSIONS

    def send(dimension, kind):
        nonce = str(uuid4())
        context = LLMCallContext(tenant_id=job.tenant_id, job_id=job.id, purpose=kind)
        review = dimension == "review"
        steps_scoring._observe_call(context, dimension, "review" if review else "initial", nonce)
        body = {"metadata": {"nonce": nonce}}
        if kind == "steps_judge":
            body["response_format"] = {"json_schema": {"schema": {"type": "object", "properties": {}}}}
        else:
            schema = "feedback_assistant_review" if review else "feedback_assistant_cards"
            body["response_format"] = {"json_schema": {"name": schema}}
            evidence = (dict(cards=[dict(dimension="description", did_well=[], next_step=dict(step_id="des_6"))])
                        if review else dict(acts=[], steps=[], did_well_steps=[], next_step=dict(step_id="des_6")))
            body["messages"] = [{}, {"content": "\n## Evidence\n" + json.dumps(evidence) + "\n## Task\n"}]
        return SmokeStepsTransport(kind).send(json.dumps(body).encode())

    for kind in ("steps_judge", "steps_cards"):
        with ThreadPoolExecutor(max_workers=4) as pool:
            assert all(reply.status == 200 for reply in pool.map(lambda dim: send(dim, kind), JUDGE_DIMENSIONS))
    assert send("review", "steps_cards").status == 200


def test_worker_delays_hold_slots_and_record_queue_wait(client, monkeypatch, caplog, worker_patches, distributions):
    from app.services import jobs
    from app.db.session import SessionLocal
    from app.models.jobs import JobRunModel
    from scripts import scale_worker

    def handler(job):
        model_calls(job)
        bench.mark(job.id, "score_stored")
        bench.mark(job.id, "feedback_served")
        return {"ok": True}

    monkeypatch.setattr(jobs, "JOB_TYPES", {"score": replace(jobs.JOB_TYPES["score"], run=handler)})
    caplog.set_level(logging.INFO, logger="aiw.scale")
    distribution = dict(median=.03, p95=.03, cap=.03)
    distributions.update(judge=distribution, card=distribution)
    bench = scale_worker.install_worker(seed=17, distributions=distributions)
    now = datetime.now(timezone.utc)
    ids = [str(uuid4()) for _ in range(3)]
    with SessionLocal() as db:
        db.add_all([JobRunModel(id=key, tenant_id="tenant_a", created_by="test", job_type="score",
                               target_type="session", target_id=str(uuid4()), status="pending", request_payload={},
                               attempt_count=0, max_attempts=1, created_at=now, updated_at=now, next_attempt_at=now)
                    for key in ids])
        db.commit()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(jobs.process_jobs_once, worker_id=f"scale-test-{index}") for index in range(3)]
        assert all(future.result(timeout=5) for future in futures)
    with SessionLocal() as db:
        assert all(db.get(JobRunModel, key).status == "completed" for key in ids)
    events = [json.loads(record.message) for record in caplog.records if record.name == "aiw.scale"]
    waits = [row["queue_wait_ms"] for row in events if row["event"] == "scale_queue_wait"]
    assert len(waits) == 3 and max(waits) >= 60
    slots = [row["slots_in_use"] for row in events if row["event"] == "scale_worker_slots"]
    assert max(slots) == 2 and slots[-1] == 0
    scores = [row for row in events if row["event"] == "scale_score_job"]
    assert len(scores) == 3
    assert all([call["delay_seconds"] for call in row["calls"]] == pytest.approx([.03] * 9) for row in scores)
    assert all(row["succeeded"] and row["feedback_served_ms"] >= 90 for row in scores)


def test_worker_failure_releases_slot_and_records_failed_attempt(monkeypatch, caplog, worker_patches, distributions):
    from app.services import jobs
    from scripts import scale_worker
    from scripts import scale_workload

    def fail(job):
        raise RuntimeError("failed")

    monkeypatch.setattr(jobs, "JOB_TYPES", {"score": replace(jobs.JOB_TYPES["score"], run=fail)})
    monkeypatch.setattr(jobs, "record_queue_wait", lambda **kwargs: None)
    monkeypatch.setattr(scale_workload, "model_delay", lambda *args, **kwargs: pytest.fail("worker revalidated distributions"))
    caplog.set_level(logging.INFO, logger="aiw.scale")
    scale_worker.install_worker(seed=42, distributions=distributions)
    for _ in range(2):
        with pytest.raises(RuntimeError, match="failed"):
            jobs._execute_job(SimpleNamespace(id="job", job_type="score", target_id="same", attempt_count=1,
                                             created_at=datetime.now(timezone.utc)))
    events = [json.loads(record.message) for record in caplog.records if record.name == "aiw.scale"]
    scores = [row for row in events if row["event"] == "scale_score_job"]
    assert len(scores) == 2 and all(not row["succeeded"] and not row["calls"] for row in scores)
    assert events[-1]["slots_in_use"] == 0


def test_worker_installs_boundary_and_persistence_hooks_without_outer_sleep(monkeypatch, caplog, worker_patches, distributions):
    from app.services import jobs, steps_scoring, score_job_evaluation
    from scripts import scale_worker
    persisted, served, sleeps = [], [], []
    monkeypatch.setattr(score_job_evaluation, "persist_score_report", lambda job: persisted.append(job.id))
    monkeypatch.setattr(steps_scoring, "serve_steps_feedback", lambda job: served.append(job.id))
    monkeypatch.setattr(jobs, "record_queue_wait", lambda **kwargs: None)
    monkeypatch.setattr("time.sleep", sleeps.append)

    def handler(job):
        model_calls(job)
        score_job_evaluation.persist_score_report(job)
        steps_scoring.serve_steps_feedback(job)
        return {"ok": True}

    monkeypatch.setattr(jobs, "JOB_TYPES", {"score": replace(jobs.JOB_TYPES["score"], run=handler)})
    caplog.set_level(logging.INFO, logger="aiw.scale")
    distributions.update(judge=dict(median=1, p95=1, cap=1), card=dict(median=2, p95=2, cap=2))
    scale_worker.install_worker(seed=42, distributions=distributions)
    now = datetime.now(timezone.utc)
    jobs.record_queue_wait(ready_at=now, claimed_at=now, job_type="score")
    job = SimpleNamespace(id="job", tenant_id="test", job_type="score", target_id="same", attempt_count=1, created_at=now)
    assert jobs._execute_job(job) == {"ok": True}
    assert sorted(sleeps) == [1] * 4 + [2] * 5
    assert persisted == served == ["job"]
    events = [json.loads(record.message) for record in caplog.records if record.name == "aiw.scale"]
    score = next(row for row in events if row["event"] == "scale_score_job")
    assert score["succeeded"] and len(score["calls"]) == 9
    review, = [call for call in score["calls"] if call["stage"] == "review"]
    assert review["kind"] == "card" and review["dimension"] == "review"
    assert 0 <= score["score_stored_ms"] <= score["feedback_served_ms"] <= score["finished_ms"]


def test_feedback_model_calls_receive_seeded_worker_delays(monkeypatch):
    from app.providers import registry
    from scripts.scale_workload import install_provider
    from app.providers.llm_call_context import LLMCallContext

    monkeypatch.setattr(registry, "SmokeProvider", registry.SmokeProvider)
    monkeypatch.setattr(registry.SmokeProvider, "evaluate_structured", lambda *a, **k: SimpleNamespace(content="{}"))
    monkeypatch.setattr("app.db.llm_call_records.record_llm_call", lambda **k: None)
    monkeypatch.setattr("app.core.analytics_events.emit_ai_call_completed", lambda **k: None)
    slept = []
    monkeypatch.setattr("time.sleep", slept.append)
    install_provider(None, seed=17, worker_delays={"median": 1, "p95": 2, "cap": 3})
    provider = registry.SmokeProvider(agent_type="evaluator")
    for purpose in ("feedback_assistant_cards", "feedback_assistant_chat", "feedback_assistant_cards"):
        provider.evaluate_structured("", context=LLMCallContext(tenant_id="test", job_id="job", purpose=purpose))
    assert len(slept) == 3 and all(0 < delay <= 3 for delay in slept)
    assert slept[0] == slept[2] != slept[1]
