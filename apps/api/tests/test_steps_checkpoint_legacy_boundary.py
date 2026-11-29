"""A pre-B3 job starts one explicit post-upgrade evidence window."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from aiw_scoring.engine_runner import Response
from sqlalchemy import JSON, delete, insert, null, select

from app.db.session import SessionLocal
from app.models.entities import ScoreRunModel
from app.models.events import EventLogModel
from app.models.jobs import JobRunModel
from app.models.judge_checkpoints import StepsJudgeCheckpointModel as Checkpoint
from app.models.sessions import SessionModel
from app.models.workspace import CandidateWorkspaceMessageModel
from app.providers.llm_call_context import JobRuntimeExceeded
from app.repositories.runtime import session_repository
from app.services import jobs, score_job, steps_checkpoint_store, steps_judging
from app.services.score_run import RubricProvenance, record_score_run
from app.services.steps_smoke_transport import card_answer
from helpers import enqueue_live_score_job_for_test
from test_score_results_columns import running_job
from test_steps_checkpoint_event_boundary import capture_objective_inputs, capture_prepared, settle, unfinished_turn
from test_steps_score_job import _calls, _served
from test_steps_score_job import steps as steps


def legacy_job(session_id):
    enqueued = enqueue_live_score_job_for_test(session_id)
    legacy_id = str(uuid4())
    with SessionLocal.begin() as db:
        job = db.get(JobRunModel, str(enqueued.job_id))
        job.status, job.attempt_count, job.max_attempts = "failed_permanent", 1, 3
        job.completed_at = datetime.now(UTC)
        db.get(SessionModel, str(session_id)).final_response = db.scalars(select(
            CandidateWorkspaceMessageModel.body).where(
                CandidateWorkspaceMessageModel.session_id == str(session_id))).first()
        # Omit the added column, as a migrated pre-B3 row does. ORM None can mean JSON null.
        db.execute(insert(ScoreRunModel.__table__).values(
            id=legacy_id, tenant_id=job.tenant_id, session_id=str(session_id),
            scorer_version="test", rubric_record_id="r1", rubric_version="1.0",
            status="failed", is_current=False, job_id=job.id, job_attempt=1,
        ))
        assert db.scalar(select(ScoreRunModel.judge_checkpoint_provenance.is_(None)).where(
            ScoreRunModel.id == legacy_id)) is True
        assert db.scalars(select(Checkpoint).where(Checkpoint.job_id == job.id)).all() == []
    return str(enqueued.job_id), legacy_id


@pytest.mark.parametrize("task", ["t1", "t2"])
@pytest.mark.parametrize("arrival", ["during", "between"])
def test_legacy_requeue_freezes_post_upgrade_evidence_and_reuses_judges(
    steps, client, reviewer_headers, monkeypatch, task, arrival,
):
    pair = steps()
    unfinished_turn(pair["t1"])
    if task == "t2":
        unfinished_turn(pair["t2"])
        score_job._handle_score_session(running_job(session_repository.get_session(pair["t1"])))
    session_id = pair[task]
    job_id, legacy_id = legacy_job(session_id)
    with SessionLocal() as db:
        ids = {str(session_id)} | ({str(pair["t1"])} if task == "t2" else set())
        expected_boundary = {sid: max(db.scalars(select(EventLogModel.stream_position).where(
            EventLogModel.tenant_id == "tenant_a", EventLogModel.session_id == sid)), default=0) for sid in ids}
    prepared = capture_prepared(monkeypatch)
    objective = capture_objective_inputs(monkeypatch)

    def late_replies():
        settle(pair["t1"], "completed")
        if task == "t2":
            settle(pair["t2"], "completed")

    if arrival == "during":
        actual = steps_checkpoint_store.load
        fired = []

        def loaded(*args, **kwargs):
            result = actual(*args, **kwargs)
            if not fired:
                fired.append(True)
                late_replies()
            return result

        monkeypatch.setattr(steps_checkpoint_store, "load", loaded)
    steps.answers["steps_cards"] = lambda _: Response(500)
    response = client.post(f"/v1/jobs/{job_id}/requeue", headers=reviewer_headers)
    assert response.status_code == 200, response.text
    assert jobs.process_jobs_once()
    with SessionLocal() as db:
        failed = db.get(JobRunModel, job_id)
        assert failed.status == "retrying"
        assert "steps_cards_call_failed" in failed.error_detail
        first = db.scalars(select(ScoreRunModel).where(
            ScoreRunModel.job_id == job_id, ScoreRunModel.job_attempt == 2)).one()
        boundary = first.judge_checkpoint_provenance["event_boundaries"]
        assert boundary == expected_boundary
    assert len([row for row in _calls(session_id) if row.purpose == "steps_judge"]) == 4
    if arrival == "between":
        late_replies()
    with SessionLocal.begin() as db:
        db.get(JobRunModel, job_id).next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
    steps.answers["steps_cards"] = card_answer
    assert jobs.process_jobs_once()
    assert prepared[0] == prepared[1]
    assert objective[0] == objective[1]
    assert len([row for row in _calls(session_id) if row.purpose == "steps_judge"]) == 4
    assert _served(session_id) is not None
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        assert job.status == "completed" and job.attempt_count == 3
        assert db.scalar(select(ScoreRunModel.judge_checkpoint_provenance.is_(None)).where(
            ScoreRunModel.id == legacy_id)) is True
        current = db.scalars(select(ScoreRunModel).where(
            ScoreRunModel.job_id == job_id, ScoreRunModel.job_attempt == 3)).one()
        assert current.judge_checkpoint_provenance["event_boundaries"] == boundary
        assert {source["source_job_attempt"] for source in current.judge_checkpoint_provenance["dimensions"].values()} == {2}


def claim(job_id, attempt):
    with SessionLocal.begin() as db:
        job = db.get(JobRunModel, job_id)
        job.status, job.attempt_count, job.lease_owner = "running", attempt, "legacy-test-worker"
        db.flush()
        db.expunge(job)
        return job


def checkpoints(job_id):
    with SessionLocal() as db:
        return [{column.key: getattr(row, column.key) for column in row.__mapper__.column_attrs}
                for row in db.scalars(select(Checkpoint).where(Checkpoint.job_id == job_id).order_by(Checkpoint.dimension))]


def failed_initialized_attempt(steps):
    pair = steps()
    job_id, legacy_id = legacy_job(pair["t1"])
    steps.answers["steps_cards"] = lambda _: Response(500)
    with pytest.raises(RuntimeError, match="^steps_cards_call_failed:"):
        score_job._handle_score_session(claim(job_id, 2))
    return pair, job_id, legacy_id


def test_initialized_legacy_anchor_survives_failure_without_checkpoints(steps, monkeypatch):
    pair = steps()
    unfinished_turn(pair["t1"])
    job_id, legacy_id = legacy_job(pair["t1"])
    prepared = capture_prepared(monkeypatch)
    objective = capture_objective_inputs(monkeypatch)
    actual = steps_judging.score_session

    def stopped(*args, **kwargs):
        raise JobRuntimeExceeded("job_runtime_exceeded")

    monkeypatch.setattr(steps_judging, "score_session", stopped)
    with pytest.raises(JobRuntimeExceeded):
        score_job._handle_score_session(claim(job_id, 2))
    assert checkpoints(job_id) == []
    with SessionLocal() as db:
        receipt = dict(db.scalars(select(ScoreRunModel).where(
            ScoreRunModel.job_id == job_id, ScoreRunModel.job_attempt == 2)).one().judge_checkpoint_provenance)
    settle(pair["t1"], "completed")
    monkeypatch.setattr(steps_judging, "score_session", actual)
    score_job._handle_score_session(claim(job_id, 3))
    assert prepared[0] == prepared[1] and objective[0] == objective[1]
    assert len([row for row in _calls(pair["t1"]) if row.purpose == "steps_judge"]) == 4
    assert _served(pair["t1"]) is not None
    with SessionLocal() as db:
        history = db.scalars(select(ScoreRunModel).where(ScoreRunModel.job_id == job_id)
                             .order_by(ScoreRunModel.job_attempt)).all()
        assert history[0].id == legacy_id
        assert history[1].judge_checkpoint_provenance == receipt
        assert history[2].judge_checkpoint_provenance["event_boundaries"] == receipt["event_boundaries"]


@pytest.mark.parametrize("metadata,code", [
    (JSON.NULL, "steps_checkpoint_event_boundary_invalid"),
    ({}, "steps_checkpoint_original_boundary_missing"),
    ({"event_boundary_version": 2, "event_boundaries": {}}, "steps_checkpoint_event_boundary_invalid"),
    ({"event_boundary_version": 1, "event_boundaries": {}}, "steps_checkpoint_event_boundary_invalid"),
])
def test_present_metadata_never_becomes_legacy_initialization(steps, metadata, code):
    pair = steps()
    job_id, legacy_id = legacy_job(pair["t1"])
    with SessionLocal.begin() as db:
        db.get(ScoreRunModel, legacy_id).judge_checkpoint_provenance = metadata
    with SessionLocal() as db:
        assert db.scalar(select(ScoreRunModel.judge_checkpoint_provenance.is_(None)).where(
            ScoreRunModel.id == legacy_id)) is False
        if metadata is JSON.NULL:
            assert db.get(ScoreRunModel, legacy_id).judge_checkpoint_provenance is None
    with pytest.raises(RuntimeError, match="^" + code + "$"):
        score_job._handle_score_session(claim(job_id, 2))
    assert _calls(pair["t1"]) == [] and checkpoints(job_id) == []
    assert _served(pair["t1"]) is None


@pytest.mark.parametrize("different_session", [False, True])
def test_saved_dimensions_prevent_unknown_legacy_boundary_initialization(steps, different_session):
    pair, job_id, _ = failed_initialized_attempt(steps)
    with SessionLocal.begin() as db:
        for run in db.scalars(select(ScoreRunModel).where(ScoreRunModel.job_id == job_id)):
            run.judge_checkpoint_provenance = null()
        if different_session:
            for row in db.scalars(select(Checkpoint).where(Checkpoint.job_id == job_id)):
                row.session_id = str(pair["t2"])
    saved = checkpoints(job_id)
    assert len(saved) == 4
    calls = {row.id for row in _calls(pair["t1"])}
    with pytest.raises(RuntimeError, match="^steps_checkpoint_original_boundary_missing$"):
        score_job._handle_score_session(claim(job_id, 3))
    assert checkpoints(job_id) == saved
    assert {row.id for row in _calls(pair["t1"])} == calls and _served(pair["t1"]) is None


@pytest.mark.parametrize("damage,code", [
    ("json_null", "steps_checkpoint_event_boundary_invalid"),
    ("sql_null", "steps_checkpoint_original_boundary_missing"),
    ("missing", "steps_checkpoint_original_boundary_missing"),
    ("version", "steps_checkpoint_event_boundary_invalid"),
    ("foreign", "steps_checkpoint_event_boundary_invalid"),
    ("conflict", "steps_checkpoint_event_boundary_mismatch"),
])
def test_later_damaged_history_cannot_be_skipped_to_reuse_an_anchor(steps, damage, code):
    pair, job_id, _ = failed_initialized_attempt(steps)
    saved = checkpoints(job_id)
    later = record_score_run(tenant_id="tenant_a", session_id=str(pair["t1"]), scorer_version="test",
        rubric=RubricProvenance("r1", "1.0", None), status="failed", is_current=False, job_id=job_id, job_attempt=3)
    with SessionLocal.begin() as db:
        original = db.scalars(select(ScoreRunModel).where(
            ScoreRunModel.job_id == job_id, ScoreRunModel.job_attempt == 2)).one()
        receipt = dict(original.judge_checkpoint_provenance)
        if damage == "version":
            receipt["event_boundary_version"] = 2
        elif damage == "foreign":
            receipt["event_boundaries"] = {str(uuid4()): 1}
        elif damage == "conflict":
            receipt["event_boundaries"] = {str(pair["t1"]): receipt["event_boundaries"][str(pair["t1"])] + 1}
        elif damage == "missing":
            receipt = {}
        db.get(ScoreRunModel, later["id"]).judge_checkpoint_provenance = (
            JSON.NULL if damage == "json_null" else null() if damage == "sql_null" else receipt)
    calls = {row.id for row in _calls(pair["t1"])}
    with pytest.raises(RuntimeError, match="^" + code + "$"):
        score_job._handle_score_session(claim(job_id, 4))
    assert checkpoints(job_id) == saved and {row.id for row in _calls(pair["t1"])} == calls


@pytest.mark.parametrize("lost", ["owner", "status", "attempt"])
def test_legacy_initialization_requires_the_live_claim(steps, lost):
    pair = steps()
    job_id, _ = legacy_job(pair["t1"])
    invoking = claim(job_id, 2)
    with SessionLocal.begin() as db:
        current = db.get(JobRunModel, job_id)
        if lost == "owner":
            current.lease_owner = "replacement-worker"
        elif lost == "status":
            current.status = "retrying"
        else:
            current.attempt_count = 3
    with pytest.raises(RuntimeError, match="^score_attempt_superseded$"):
        score_job._handle_score_session(invoking)
    assert _calls(pair["t1"]) == [] and checkpoints(job_id) == []


def test_checkpoint_appearing_after_setup_prevents_legacy_initialization(steps, monkeypatch):
    pair, job_id, _ = failed_initialized_attempt(steps)
    saved = checkpoints(job_id)[0]
    with SessionLocal.begin() as db:
        db.execute(delete(Checkpoint).where(Checkpoint.job_id == job_id))
        for run in db.scalars(select(ScoreRunModel).where(ScoreRunModel.job_id == job_id)):
            run.judge_checkpoint_provenance = null()
    actual = steps_checkpoint_store.freeze_job_event_boundaries

    def appeared(db, job, events):
        with SessionLocal.begin() as writer:
            writer.add(Checkpoint(**saved))
        return actual(db, job, events)

    monkeypatch.setattr(steps_checkpoint_store, "freeze_job_event_boundaries", appeared)
    calls = {row.id for row in _calls(pair["t1"])}
    with pytest.raises(RuntimeError, match="^steps_checkpoint_original_boundary_missing$"):
        score_job._handle_score_session(claim(job_id, 3))
    assert checkpoints(job_id) == [saved] and {row.id for row in _calls(pair["t1"])} == calls


@pytest.mark.parametrize("anchored", [False, True])
def test_history_for_another_session_cannot_be_hidden_during_boundary_selection(steps, anchored):
    if anchored:
        pair, job_id, _ = failed_initialized_attempt(steps)
        later = record_score_run(tenant_id="tenant_a", session_id=str(pair["t2"]), scorer_version="test",
            rubric=RubricProvenance("r1", "1.0", None), status="failed", is_current=False, job_id=job_id, job_attempt=3)
        attempt, wrong_id = 4, later["id"]
    else:
        pair = steps()
        job_id, wrong_id = legacy_job(pair["t1"])
        with SessionLocal.begin() as db:
            db.get(ScoreRunModel, wrong_id).session_id = str(pair["t2"])
        attempt = 2
    with SessionLocal() as db:
        assert db.get(ScoreRunModel, wrong_id).session_id == str(pair["t2"])
    saved, calls = checkpoints(job_id), {row.id for row in _calls(pair["t1"])}
    with pytest.raises(RuntimeError, match="^steps_checkpoint_event_boundary_invalid$"):
        score_job._handle_score_session(claim(job_id, attempt))
    assert checkpoints(job_id) == saved and {row.id for row in _calls(pair["t1"])} == calls


def test_checkpoint_without_job_history_blocks_boundary_creation(steps):
    pair, source_job, _ = failed_initialized_attempt(steps)
    target = running_job(session_repository.get_session(pair["t1"]))
    saved = {**checkpoints(source_job)[0], "job_id": target.id}
    with SessionLocal.begin() as db:
        db.add(Checkpoint(**saved))
    with SessionLocal() as db:
        assert db.scalars(select(ScoreRunModel).where(ScoreRunModel.job_id == target.id)).all() == []
    calls = {row.id for row in _calls(pair["t1"])}
    with pytest.raises(RuntimeError, match="^steps_checkpoint_original_boundary_missing$"):
        score_job._handle_score_session(target)
    assert checkpoints(target.id) == [saved] and {row.id for row in _calls(pair["t1"])} == calls
