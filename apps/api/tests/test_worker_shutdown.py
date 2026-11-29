from dataclasses import replace
import os
import json
import logging
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.jobs import JobAttemptModel, JobRunModel
from app.models.entities import ScoreRunModel
from app.services import jobs
from app.services.score_run import (
    RubricProvenance,
    complete_score_run,
    record_score_run,
    terminalize_orphan_score_runs,
)
from helpers import ensure_session


def test_shutdown_refunds_two_interruptions_then_exhausts_retry_budget(client, monkeypatch):
    job_id = str(uuid4())
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        db.add(JobRunModel(
            id=job_id, tenant_id="tenant_a", created_by="tester", job_type="memory_reindex",
            target_type="session", target_id=str(uuid4()), request_payload={},
            status="pending", attempt_count=0, max_attempts=3,
            created_at=now, updated_at=now,
        ))
        db.commit()

    from app.core.principal_context import with_principal
    from app.services.job_dispatch import worker_principal_for_tenant

    for attempt_no in range(1, 7):
        with with_principal(worker_principal_for_tenant("tenant_a")):
            assert jobs._claim_next_job(worker_id="stopped-worker", now=now) is not None
        assert jobs.release_worker_jobs(tenant_id="tenant_a", worker_id="stopped-worker") == 1
        with SessionLocal() as db:
            job = db.get(JobRunModel, job_id)
            assert job.status == "pending"
            assert job.attempt_count == attempt_no
            assert job.max_attempts == 3 + min(attempt_no, 2)
            assert job.lease_owner is None
            assert job.lease_expires_at is None
            attempts = db.scalars(select(JobAttemptModel).where(JobAttemptModel.job_id == job_id)).all()
            assert len(attempts) == attempt_no
            assert all(attempt.status == "interrupted" for attempt in attempts)

    executions = []
    monkeypatch.setitem(
        jobs.JOB_TYPES, "memory_reindex",
        replace(jobs.JOB_TYPES["memory_reindex"], run=lambda job: executions.append(job.id) or {}),
    )
    assert jobs.process_jobs_once(worker_id="next-worker")
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        assert job.status == "failed_permanent"
        assert job.error_code == "retry_exhausted"
        assert job.attempt_count == 7
        assert job.max_attempts == 5
        assert job.lease_owner is None
        assert job.lease_expires_at is None
    assert executions == []
    assert not jobs.process_jobs_once(worker_id="next-worker")


@pytest.mark.parametrize("attempt_no", [1, 3])
def test_interrupted_score_attempt_preserves_history_and_retry_budget(client, monkeypatch, caplog, attempt_no):
    job_id = str(uuid4())
    session_id = ensure_session(uuid4())
    now = datetime.now(timezone.utc)
    rubric = RubricProvenance("r1", "1.0", None)
    with SessionLocal() as db:
        db.add(JobRunModel(
            id=job_id, tenant_id="tenant_a", created_by="tester", job_type="score",
            target_type="session", target_id=session_id, request_payload={},
            result_payload={"preserved": True}, idempotency_scope="shutdown", idempotency_key=job_id,
            status="running", attempt_count=attempt_no, max_attempts=3,
            lease_owner="old-worker", lease_expires_at=now, created_at=now, updated_at=now,
        ))
        db.flush()
        db.add(JobAttemptModel(
            id=str(uuid4()), tenant_id="tenant_a", job_id=job_id, attempt_no=attempt_no,
            status="running", started_at=now,
        ))
        db.commit()
    interrupted_run = record_score_run(
        tenant_id="tenant_a", session_id=session_id, scorer_version="test", rubric=rubric,
        status="running", is_current=False, job_id=job_id, job_attempt=attempt_no,
    )
    monkeypatch.setattr(jobs.logger, "disabled", False)
    caplog.set_level(logging.INFO, logger="aiw.jobs")
    assert jobs.release_worker_jobs(tenant_id="tenant_a", worker_id="old-worker") == 1
    assert jobs.release_worker_jobs(tenant_id="tenant_a", worker_id="old-worker") == 0
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        assert job.status == "pending"
        assert job.lease_owner is None
        assert job.lease_expires_at is None
        assert job.next_attempt_at <= datetime.now(timezone.utc)
        assert job.result_payload == {"preserved": True}
        assert db.get(ScoreRunModel, interrupted_run["id"]).status == "running"

    def score(job):
        # Exercise the real score-run lifecycle without making model calls.
        assert terminalize_orphan_score_runs(tenant_id=job.tenant_id, job_id=job.id) == 1
        run = record_score_run(
            tenant_id=job.tenant_id, session_id=job.target_id, scorer_version="test", rubric=rubric,
            status="running", is_current=False, job_id=job.id, job_attempt=job.attempt_count,
        )
        complete_score_run(tenant_id=job.tenant_id, session_id=job.target_id, run_id=run["id"], status="completed")
        return {"score_run_id": run["id"]}

    monkeypatch.setitem(jobs.JOB_TYPES, "score", replace(jobs.JOB_TYPES["score"], run=score))
    assert jobs.process_jobs_once(worker_id="second-worker")
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        assert job.status == "completed", (job.error_code, job.error_detail)
        assert job.attempt_count == attempt_no + 1
        assert job.max_attempts == 4
        assert job.error_code is None
        assert job.idempotency_scope == "shutdown"
        assert job.idempotency_key == job_id
        runs = db.scalars(select(ScoreRunModel).where(ScoreRunModel.job_id == job_id)
                          .order_by(ScoreRunModel.job_attempt)).all()
        assert [(run.job_attempt, run.status, run.is_current) for run in runs] == [
            (attempt_no, "failed", False), (attempt_no + 1, "completed", True),
        ]
        assert runs[0].id == interrupted_run["id"]
        assert job.result_payload == {"score_run_id": runs[1].id}
        attempts = db.scalars(select(JobAttemptModel).where(JobAttemptModel.job_id == job_id)
                              .order_by(JobAttemptModel.attempt_no)).all()
        assert [(attempt.attempt_no, attempt.status) for attempt in attempts] == [
            (attempt_no, "interrupted"), (attempt_no + 1, "completed"),
        ]
        assert all(attempt.completed_at is not None for attempt in attempts)
    releases = [json.loads(record.message) for record in caplog.records if record.name == "aiw.jobs"
                and json.loads(record.message).get("event") == "job_released_on_shutdown"]
    assert len(releases) == 1
    assert releases[0]["job_id"] == job_id
    assert releases[0]["job_type"] == "score"
    assert releases[0]["tenant_id"] == "tenant_a"
    assert releases[0]["attempt_count"] == attempt_no


def test_shutdown_release_does_not_fetch_signing_keys(client, monkeypatch):
    from app.core import secrets
    from app.workers import supervisor

    job_id = str(uuid4())
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        db.add(JobRunModel(
            id=job_id, tenant_id="tenant_a", created_by="tester", job_type="memory_reindex",
            target_type="session", target_id=str(uuid4()), request_payload={},
            status="running", attempt_count=1, max_attempts=3,
            lease_owner="old-worker", lease_expires_at=now, created_at=now, updated_at=now,
        ))
        db.commit()

    def unavailable():
        raise RuntimeError("signing key service unavailable")

    monkeypatch.setattr(secrets, "load_managed_secrets", unavailable)
    previous_handler = signal.getsignal(signal.SIGTERM)
    try:
        supervisor._release_claims("old-worker", {"tenant_a"})
    finally:
        signal.signal(signal.SIGTERM, previous_handler)
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        assert job.status == "pending"
        assert job.lease_owner is None
        assert job.attempt_count == 1
        assert job.max_attempts == 4


@pytest.mark.parametrize(("finish", "concurrency"), [(True, 1), (False, 1), (False, 2)])
def test_sigterm_drains_or_returns_jobs_without_spending_attempts(client, tmp_path, monkeypatch, finish, concurrency):
    now = datetime.now(timezone.utc)
    job_ids = [str(uuid4()) for _ in range(concurrency + 1)]
    with SessionLocal() as db:
        for job_id in job_ids:
            db.add(JobRunModel(
                id=job_id, tenant_id="tenant_a", created_by="tester", job_type="memory_reindex",
                target_type="session", target_id=str(uuid4()), request_payload={},
                result_payload={"saved": True}, idempotency_scope="shutdown", idempotency_key=job_id,
                status="pending", attempt_count=0, max_attempts=3,
                created_at=now, updated_at=now, next_attempt_at=now,
            ))
        db.commit()

    script = tmp_path / "worker.py"
    script.write_text('''
from dataclasses import replace
import os
from pathlib import Path
import time
from app.core.config import get_settings
from app.services import jobs
from app.workers import main

root = Path(os.environ["SHUTDOWN_TEST_ROOT"])
settings = get_settings()
settings.worker_concurrency = int(os.environ["SHUTDOWN_TEST_CONCURRENCY"])
settings.worker_poll_interval_seconds = 0.01
settings.worker_heartbeat_file = str(root / "heartbeat")
settings.telemetry_enabled = False
main.enqueue_assessment_autorevoke_jobs = lambda: 0

def handler(job):
    (root / job.id).write_text(str(os.getpid()))
    while not (root / "finish").exists():
        time.sleep(0.01)
    return {"ok": True}

jobs.JOB_TYPES["memory_reindex"] = replace(jobs.JOB_TYPES["memory_reindex"], run=handler)
if __name__ == "__main__":
    # Keep the production shutdown path, with a short test drain deadline.
    from app.workers import supervisor
    supervisor.DRAIN_SECONDS = 0.5
    raise SystemExit(main.run_worker())
''')
    env = {
        **os.environ,
        "PYTHONPATH": str(Path("apps/api").resolve()),
        "SHUTDOWN_TEST_ROOT": str(tmp_path),
        "SHUTDOWN_TEST_CONCURRENCY": str(concurrency),
    }
    task = json.loads(Path("deploy/aws/ecs/task-definitions/worker.json").read_text())
    command = next(container["command"] for container in task["containerDefinitions"] if container["name"] == "worker")
    command[-1] = command[-1].replace("python apps/api/scripts/validate_runtime_env.py", "true").replace(
        "python -m app.workers.main", f"{shlex.quote(sys.executable)} {shlex.quote(str(script))}",
    )
    with (tmp_path / "worker.log").open("w") as log:
        process = subprocess.Popen(command, env=env, stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 30
            while len([job_id for job_id in job_ids if (tmp_path / job_id).exists()]) < concurrency:
                assert process.poll() is None, (tmp_path / "worker.log").read_text()
                assert time.monotonic() < deadline, (tmp_path / "worker.log").read_text()
                time.sleep(0.02)
            claimed = [job_id for job_id in job_ids if (tmp_path / job_id).exists()]
            process.send_signal(signal.SIGTERM)
            process.send_signal(signal.SIGTERM)
            if finish:
                time.sleep(0.1)
                (tmp_path / "finish").touch()
            assert process.wait(timeout=25) == 0, (tmp_path / "worker.log").read_text()
            for child_pid in {(tmp_path / job_id).read_text() for job_id in claimed}:
                with pytest.raises(ProcessLookupError):
                    os.kill(int(child_pid), 0)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)

    releases = [json.loads(line[line.index("{"):]) for line in (tmp_path / "worker.log").read_text().splitlines()
                if '"event": "job_released_on_shutdown"' in line]
    assert sorted(event["job_id"] for event in releases) == ([] if finish else sorted(claimed))
    assert all(event["job_type"] == "memory_reindex" and event["tenant_id"] == "tenant_a"
               and event["attempt_count"] == 1 for event in releases)
    with SessionLocal() as db:
        for job_id in job_ids:
            job = db.get(JobRunModel, job_id)
            assert job.idempotency_scope == "shutdown"
            assert job.idempotency_key == job_id
            assert job.lease_owner is None
            assert job.lease_expires_at is None
            if job_id in claimed and finish:
                assert job.status == "completed"
                assert job.attempt_count == 1
                assert job.result_payload == {"ok": True}
            else:
                assert job.status == "pending"
                assert job.attempt_count == (1 if job_id in claimed else 0)
                assert job.result_payload == {"saved": True}
            assert job.max_attempts == (4 if job_id in claimed and not finish else 3)
            attempts = db.scalars(select(JobAttemptModel).where(JobAttemptModel.job_id == job_id)).all()
            assert [a.status for a in attempts] == (["completed" if finish else "interrupted"]
                                                   if job_id in claimed else [])
            assert all(attempt.completed_at is not None for attempt in attempts)

    monkeypatch.setitem(
        jobs.JOB_TYPES, "memory_reindex",
        replace(jobs.JOB_TYPES["memory_reindex"], run=lambda _job: {"second_worker": True}),
    )
    if not finish:
        for _ in job_ids:
            assert jobs.process_jobs_once(worker_id="second-worker")
        with SessionLocal() as db:
            for job_id in claimed:
                job = db.get(JobRunModel, job_id)
                assert job.status == "completed"
                assert job.attempt_count == 2
                assert job.max_attempts == 4
                assert job.result_payload == {"second_worker": True}
