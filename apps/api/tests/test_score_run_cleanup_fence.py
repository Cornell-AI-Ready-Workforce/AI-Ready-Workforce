"""Score setup cleans up orphans without closing the invoking or newer run."""

from uuid import uuid4

import pytest
from sqlalchemy import insert

from app.db.session import SessionLocal
from app.models.entities import ScoreRunModel
from app.repositories.runtime import session_repository
from app.services import score_job_setup, score_run
from test_score_results_columns import running_job
from test_steps_checkpoint_recovery import reclaim
from test_steps_score_job import steps as steps
from test_steps_score_job_attempts import WorkerStopped


def test_stale_setup_leaves_the_reclaimed_attempt_running(steps, monkeypatch):
    session_id = steps()["t1"]
    stale_job = running_job(session_repository.get_session(session_id))
    load_stream_slice = score_job_setup.load_stream_slice
    live_run_id = None

    def reclaim_during_setup(*args, **kwargs):
        nonlocal live_run_id
        monkeypatch.setattr(score_job_setup, "load_stream_slice", load_stream_slice)
        live_job = reclaim(stale_job)
        _, live_attempt = score_job_setup.prepare_score_job(live_job)
        live_run_id = live_attempt.id
        return load_stream_slice(*args, **kwargs)

    # Attempt 1 has passed the stage write when attempt 2 takes the lease.
    monkeypatch.setattr(score_job_setup, "load_stream_slice", reclaim_during_setup)
    with pytest.raises(RuntimeError, match="^score_attempt_superseded$"):
        score_job_setup.prepare_score_job(stale_job)

    assert live_run_id is not None
    with SessionLocal() as db:
        live_run = db.get_one(ScoreRunModel, live_run_id)
        assert (live_run.job_attempt, live_run.status) == (2, "running")


@pytest.mark.parametrize("orphan_attempt", [1, None], ids=["earlier", "null-attempt"])
def test_setup_closes_only_the_orphan_and_counts_it(steps, monkeypatch, orphan_attempt):
    session_id = steps()["t1"]
    job = reclaim(running_job(session_repository.get_session(session_id)))
    orphan_id, own_run_id = str(uuid4()), str(uuid4())
    with SessionLocal.begin() as db:
        db.execute(
            insert(ScoreRunModel.__table__).values(
                job_id=job.id, tenant_id=job.tenant_id, session_id=str(session_id),
                scorer_version="test", rubric_record_id="r1", rubric_version="1.0",
                status="running", is_current=False,
            ),
            [
                {"id": orphan_id, "job_attempt": orphan_attempt},
                {"id": own_run_id, "job_attempt": job.attempt_count},
            ],
        )

    terminalize = score_run.terminalize_orphan_score_runs
    counts = []

    def stop_after_cleanup(**kwargs):
        counts.append(terminalize(**kwargs))
        raise WorkerStopped()

    # Stop before setup tries to insert a second run for the same attempt.
    monkeypatch.setattr(score_run, "terminalize_orphan_score_runs", stop_after_cleanup)
    with pytest.raises(WorkerStopped):
        score_job_setup.prepare_score_job(job)

    with SessionLocal() as db:
        assert db.get_one(ScoreRunModel, orphan_id).status == "failed"
        assert db.get_one(ScoreRunModel, own_run_id).status == "running"
    assert counts == [1]
