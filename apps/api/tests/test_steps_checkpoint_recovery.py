"""Served-result recovery uses the invoking worker claim, not judge producer provenance."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.entities import EmployerSessionViewModel, ScoreRunModel
from app.models.jobs import JobRunModel
from app.models.judge_checkpoints import StepsJudgeCheckpointModel as Checkpoint
from app.models.sessions import SessionModel
from app.models.workspace import CandidateWorkspaceArtifactRevisionModel as Revision
from app.repositories.runtime import scoring_repository, session_repository
from app.services import score_job
from app.services.score_run import get_current_score_run
from test_score_results_columns import running_job
from test_steps_score_job import _calls, _served
from test_steps_score_job import steps as steps
from test_steps_score_job_attempts import WorkerStopped


def reclaim(job):
    with SessionLocal.begin() as db:
        row = db.get(JobRunModel, job.id)
        row.attempt_count += 1
        row.lease_owner = "reclaimed-worker"
        row.lease_expires_at = datetime.now(UTC) + timedelta(hours=1)
        db.flush()
        db.expunge(row)
    return row


def pause_materialization(monkeypatch):
    real, paused = scoring_repository.finalize_score_session_materialization, []

    def pause(**kwargs):
        paused.append(lambda: real(**kwargs))
        raise WorkerStopped()

    monkeypatch.setattr(scoring_repository, "finalize_score_session_materialization", pause)
    return real, paused


def state(session_id, job_id):
    with SessionLocal() as db:
        session = db.get(SessionModel, str(session_id))
        employer = db.scalars(select(EmployerSessionViewModel).where(
            EmployerSessionViewModel.session_id == str(session_id))).one()
        checkpoints = db.scalars(select(Checkpoint).where(Checkpoint.job_id == job_id)).all()
        return deepcopy((session.status, session.final_response, session.updated_at,
                         employer.payload, employer.updated_at,
                         {row.dimension: row.payload_sha256 for row in checkpoints}))


@pytest.mark.parametrize("condition", ["ai_feedback", "self_reflection"])
def test_reclaimed_worker_finishes_the_same_completed_run_without_new_calls(steps, monkeypatch, condition):
    pair = steps(condition)
    job = running_job(session_repository.get_session(pair["t1"]))
    real, paused = pause_materialization(monkeypatch)
    with pytest.raises(WorkerStopped):
        score_job._handle_score_session(job)
    current = get_current_score_run(tenant_id=job.tenant_id, session_id=str(pair["t1"]))
    call_ids = {row.id for row in _calls(pair["t1"])}
    served = _served(pair["t1"])
    assert (served is None) == (condition == "self_reflection")
    assert state(pair["t1"], job.id)[0] == "submitted"
    assert len(state(pair["t1"], job.id)[-1]) == 4
    with SessionLocal() as db:
        provenance = deepcopy(db.get(ScoreRunModel, current["id"]).judge_checkpoint_provenance)
    assert {source["source_job_attempt"] for source in provenance["dimensions"].values()} == {1}
    resumed = reclaim(job)
    monkeypatch.setattr(scoring_repository, "finalize_score_session_materialization", real)
    score_job._handle_score_session(resumed)
    assert get_current_score_run(tenant_id=job.tenant_id, session_id=str(pair["t1"]))["id"] == current["id"]
    assert {row.id for row in _calls(pair["t1"])} == call_ids
    assert _served(pair["t1"]) == served
    finished = state(pair["t1"], job.id)
    assert finished[0] == finished[3]["session_status"] == "scored"
    assert finished[-1] == {}
    with SessionLocal() as db:
        assert db.get(ScoreRunModel, current["id"]).judge_checkpoint_provenance == provenance
    assert len(paused) == 1


@pytest.mark.parametrize("condition", ["ai_feedback", "self_reflection"])
def test_lost_ack_after_materialization_needs_no_cleared_checkpoint(steps, monkeypatch, condition):
    pair = steps(condition)
    job = running_job(session_repository.get_session(pair["t1"]))
    real = score_job.complete_score_session

    def completed_then_stopped(*args, **kwargs):
        real(*args, **kwargs)
        raise WorkerStopped()

    monkeypatch.setattr(score_job, "complete_score_session", completed_then_stopped)
    with pytest.raises(WorkerStopped):
        score_job._handle_score_session(job)
    before = state(pair["t1"], job.id)
    assert before[0] == "scored" and before[-1] == {}
    call_ids = {row.id for row in _calls(pair["t1"])}
    current = get_current_score_run(tenant_id=job.tenant_id, session_id=str(pair["t1"]))
    with SessionLocal.begin() as db:
        revision = db.scalars(select(Revision).where(Revision.session_id == str(pair["t1"]))).first()
        revision.content = None
        db.get(ScoreRunModel, current["id"]).judge_checkpoint_provenance = None
    monkeypatch.setattr(score_job, "complete_score_session", real)
    score_job._handle_score_session(reclaim(job))
    assert get_current_score_run(tenant_id=job.tenant_id, session_id=str(pair["t1"]))["id"] == current["id"]
    assert {row.id for row in _calls(pair["t1"])} == call_ids
    assert state(pair["t1"], job.id) == before


def test_stale_caller_cannot_materialize_the_reclaimed_workers_served_run(steps, monkeypatch):
    pair = steps()
    job = running_job(session_repository.get_session(pair["t1"]))
    _real, paused = pause_materialization(monkeypatch)
    with pytest.raises(WorkerStopped):
        score_job._handle_score_session(job)
    served = _served(pair["t1"])
    resumed = reclaim(job)
    with pytest.raises(WorkerStopped):
        score_job._handle_score_session(resumed)
    assert len(paused) == 2 and _served(pair["t1"]) == served
    before = state(pair["t1"], job.id)
    with pytest.raises(RuntimeError, match="^score_attempt_superseded$"):
        paused[0]()
    assert state(pair["t1"], job.id) == before
    paused[1]()
    finished = state(pair["t1"], job.id)
    assert finished[0] == finished[3]["session_status"] == "scored"
    assert finished[-1] == {}
