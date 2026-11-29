"""Optional checkpoints preserve live scoring across projection and operational failures."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from aiw_scoring import judge_checkpoint
from aiw_scoring.engine_runner import Response
from sqlalchemy import delete, select

from app.db.session import SessionLocal
from app.models.entities import ScoreRunModel
from app.models.jobs import JobRunModel
from app.models.judge_checkpoints import StepsJudgeCheckpointModel as Checkpoint
from app.repositories.runtime import scoring_repository, session_repository
from app.services import score_job, steps_checkpoint_store, steps_judging, steps_scoring
from app.services.steps_smoke_transport import card_answer
from test_score_results_columns import running_job
from test_steps_score_job import _calls, _served
from test_steps_score_job import steps as steps
from test_steps_score_job_attempts import _set_attempt

PRIVATE = "PRIVATE-PROJECTION-DETAIL"


def skip_discernment(monkeypatch, error):
    original = steps_judging.project_dimension

    def project(dimension, cell, **kwargs):
        if dimension == "discernment":
            if error == "card_steps":
                return judge_checkpoint.card_steps({}, {})
            raise {"value": ValueError, "type": TypeError, "key": KeyError}[error](PRIVATE)
        return original(dimension, cell, **kwargs)

    monkeypatch.setattr(steps_judging, "project_dimension", project)


@pytest.mark.parametrize("condition", ["ai_feedback", "self_reflection"])
@pytest.mark.parametrize("error", ["value", "type", "key", "card_steps"])
def test_projection_failure_skips_one_checkpoint_without_changing_serving(
    steps, monkeypatch, caplog, condition, error,
):
    pair = steps(condition)
    job = running_job(session_repository.get_session(pair["t1"]))
    skip_discernment(monkeypatch, error)
    score_job._handle_score_session(job)
    assert session_repository.get_session(pair["t1"]).status == "scored"
    result = scoring_repository.get_report(pair["t1"]).score_result
    assert len(result.session_record.dimensions) == 4
    assert len([row for row in _calls(pair["t1"]) if row.purpose == "steps_judge"]) == 4
    assert (_served(pair["t1"]) is None) == (condition == "self_reflection")
    with SessionLocal() as db:
        receipt = db.get(ScoreRunModel, str(result.score_run_id)).judge_checkpoint_provenance
        assert set(receipt["dimensions"]) == {"description", "delegation", "diligence"}
        assert receipt["skipped_dimensions"] == ["discernment"]
        assert db.scalars(select(Checkpoint).where(Checkpoint.job_id == job.id)).all() == []
    assert "steps_checkpoint_projection_skipped" in caplog.text
    assert PRIVATE not in caplog.text


@pytest.mark.parametrize("damage", ["missing", "overlap", "unsupported"])
def test_projection_skip_does_not_hide_lost_or_damaged_acknowledged_provenance(steps, monkeypatch, damage):
    pair = steps()
    job = running_job(session_repository.get_session(pair["t1"]))
    skip_discernment(monkeypatch, "value")
    original = steps_scoring._write_cards

    def damaged(*args, **kwargs):
        result = original(*args, **kwargs)
        with SessionLocal.begin() as db:
            run = db.scalars(select(ScoreRunModel).where(ScoreRunModel.job_id == job.id)).one()
            if damage == "missing":
                db.execute(delete(Checkpoint).where(Checkpoint.job_id == job.id,
                                                   Checkpoint.dimension == "description"))
            else:
                run.judge_checkpoint_provenance = {**run.judge_checkpoint_provenance,
                    "skipped_dimensions": ["description" if damage == "overlap" else "unknown", "discernment"]}
        return result

    monkeypatch.setattr(steps_scoring, "_write_cards", damaged)
    with pytest.raises(RuntimeError, match="^steps_checkpoint_source_mismatch$"):
        score_job._handle_score_session(job)
    assert _served(pair["t1"]) is None


def late_event(session_id):
    turn = str(uuid4())
    session_repository.append_events(session_id, [{
        "event_type": "assistant_turn_failed",
        "payload": {"actor_type": "assistant", "assistant_turn_id": turn,
                    "request_message_id": str(uuid4()), "error_code": "candidate_workspace_mutation_closed"},
        "producer_event_id": f"assistant-turn-terminal:{turn}",
    }], producer="assistant")


@pytest.mark.parametrize("arrival", ["during", "between"])
def test_late_operational_event_keeps_the_frozen_score_and_judge_checkpoints(steps, monkeypatch, arrival):
    pair = steps()
    job = running_job(session_repository.get_session(pair["t1"]))
    if arrival == "during":
        original = steps_checkpoint_store.load

        def loaded(*args, **kwargs):
            restored = original(*args, **kwargs)
            late_event(pair["t1"])
            return restored

        monkeypatch.setattr(steps_checkpoint_store, "load", loaded)
    else:
        steps.answers["steps_cards"] = lambda _: Response(500)
        with pytest.raises(RuntimeError, match="^steps_cards_call_failed:"):
            score_job._handle_score_session(job)
        late_event(pair["t1"])
        steps.answers["steps_cards"] = card_answer
        job = _set_attempt(job.id, 2)
    score_job._handle_score_session(job)
    assert _served(pair["t1"]) is not None
    assert len([row for row in _calls(pair["t1"]) if row.purpose == "steps_judge"]) == 4


def test_current_owner_can_complete_after_the_lease_clock_expires(steps, monkeypatch):
    pair = steps()
    job = running_job(session_repository.get_session(pair["t1"]))
    original = steps_scoring._write_cards

    def expired(*args, **kwargs):
        result = original(*args, **kwargs)
        with SessionLocal.begin() as db:
            db.get(JobRunModel, job.id).lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        return result

    monkeypatch.setattr(steps_scoring, "_write_cards", expired)
    score_job._handle_score_session(job)
    assert session_repository.get_session(pair["t1"]).status == "scored"
    assert _served(pair["t1"]) is not None
