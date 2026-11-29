"""A logical scoring job keeps its original events across real turn settlements."""

import pytest
from uuid import uuid4
from aiw_scoring.engine_api import checkpoint_digest
from aiw_scoring.engine_runner import Response
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.entities import ScoreRunModel
from app.models.events import EventLogModel
from app.models.workspace import CandidateWorkspaceMessageModel
from app.models.judge_checkpoints import StepsJudgeCheckpointModel as Checkpoint
from app.providers.llm_call_context import JobRuntimeExceeded
from app.repositories.runtime import session_repository
from app.services import score_job, score_job_setup, steps_checkpoint_store, steps_judging
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_turn.events import _reject_append_if_cancelled
from app.services.steps_smoke_transport import card_answer
from test_score_results_columns import running_job
from test_steps_score_job import _calls, _served
from test_steps_score_job import steps as steps
from test_steps_score_job_attempts import _set_attempt


def unfinished_turn(session_id):
    """Keep the fixture's real pre-submit t1 start and applied change, without its completion."""
    with SessionLocal.begin() as db:
        completed = db.scalars(select(EventLogModel).where(EventLogModel.session_id == str(session_id),
            EventLogModel.event_type == "assistant_turn_completed")).one()
        position = completed.stream_position
        db.delete(completed)
        db.flush()
        for event in db.scalars(select(EventLogModel).where(EventLogModel.session_id == str(session_id),
            EventLogModel.stream_position > position).order_by(EventLogModel.stream_position)):
            event.stream_position -= 1
            db.flush()


def settle(session_id, terminal):
    with SessionLocal() as db:
        start = db.scalars(select(EventLogModel).where(EventLogModel.session_id == str(session_id),
            EventLogModel.event_type == "assistant_turn_started")).one()
        request = start.payload["request_message_id"]
        reply_body = db.scalars(select(CandidateWorkspaceMessageModel.body).where(
            CandidateWorkspaceMessageModel.session_id == str(session_id),
            CandidateWorkspaceMessageModel.role == "assistant")).first()
    if terminal == "completed":
        return workspace_service.append_assistant_reply_with_completion(
            session_id=str(session_id), body=reply_body, metadata={},
            assistant_evidence_event=dict(event_type="assistant_message", payload=dict(
                actor_type="assistant", assistant_turn_id="t1", request_message_id=request, allowed=True)),
            terminal_payload=dict(actor_type="assistant", assistant_turn_id="t1", request_message_id=request),
            terminal_producer_event_id="assistant-turn-terminal:t1",
            guard=_reject_append_if_cancelled(turn_id="t1", request_message_id=request),
        )
    turn = "orphan-control" if terminal == "orphan" else "t1"
    session_repository.append_events(session_id, [{
        "event_type": "assistant_turn_" + ("failed" if terminal == "orphan" else terminal),
        "payload": {"actor_type": "assistant", "assistant_turn_id": turn,
                    "request_message_id": request, "error_code": "assistant_turn_orphaned"},
        "producer_event_id": "assistant-turn-terminal:" + turn,
    }], producer="assistant")


def capture_prepared(monkeypatch):
    actual, prepared = steps_judging.prepare_session, []

    def capture(records, **kwargs):
        result = actual(records, **kwargs)
        prepared.append(dict(packet=checkpoint_digest(result.packet.text), context=checkpoint_digest(result.context),
            events=[(event["stream_position"], event["event_type"]) for event in records.events],
            task1_events=(None if kwargs.get("task1") is None else
                [(event["stream_position"], event["event_type"]) for event in kwargs["task1"].trace.events])))
        return result

    monkeypatch.setattr(steps_judging, "prepare_session", capture)
    return prepared


def capture_objective_inputs(monkeypatch):
    actual, snapshots = score_job_setup.scoring_input, []

    def capture(stream, **kwargs):
        result = actual(stream, **kwargs)
        snapshots.append(dict(messages=[row["message_id"] for row in stream.messages],
                              metrics=checkpoint_digest(result.objective_metrics)))
        return result

    monkeypatch.setattr(score_job_setup, "scoring_input", capture)
    return snapshots


@pytest.mark.parametrize("arrival", ["during", "between"])
@pytest.mark.parametrize("terminal,initial", [
    ("failed", None), ("cancelled", None), ("completed", None), ("orphan", "failed"),
    ("completed", "unlinked"),
])
def test_original_job_packet_keeps_initial_markers_and_real_turn_settlements(
    steps, monkeypatch, arrival, terminal, initial,
):
    pair = steps()
    unfinished_turn(pair["t1"])
    unlinked = None
    if initial == "unlinked":
        with SessionLocal.begin() as db:
            original = db.scalars(select(CandidateWorkspaceMessageModel).where(
                CandidateWorkspaceMessageModel.session_id == str(pair["t1"])).order_by(CandidateWorkspaceMessageModel.seq)).first()
            values = {column.key: getattr(original, column.key) for column in original.__mapper__.column_attrs}
            unlinked = str(uuid4())
            db.add(CandidateWorkspaceMessageModel(**{**values, "message_id": unlinked, "seq": 3}))
    elif initial:
        settle(pair["t1"], initial)
    job = running_job(session_repository.get_session(pair["t1"]))
    prepared = capture_prepared(monkeypatch)
    objective = capture_objective_inputs(monkeypatch)
    if arrival == "during":
        actual = steps_checkpoint_store.load
        fired = []

        def loaded(*args, **kwargs):
            result = actual(*args, **kwargs)
            if not fired:
                fired.append(True)
                settle(pair["t1"], terminal)
            return result

        monkeypatch.setattr(steps_checkpoint_store, "load", loaded)
    steps.answers["steps_cards"] = lambda _: Response(500)
    with pytest.raises(RuntimeError, match="^steps_cards_call_failed:"):
        score_job._handle_score_session(job)
    assert len([row for row in _calls(pair["t1"]) if row.purpose == "steps_judge"]) == 4
    if arrival == "between":
        settle(pair["t1"], terminal)
    steps.answers["steps_cards"] = card_answer
    score_job._handle_score_session(_set_attempt(job.id, 2))
    assert len(prepared) == 2
    assert prepared[1] == prepared[0]
    assert objective[1] == objective[0]
    if unlinked:
        assert unlinked in objective[0]["messages"]
    assert len([row for row in _calls(pair["t1"]) if row.purpose == "steps_judge"]) == 4
    assert _served(pair["t1"]) is not None
    if initial == "failed":
        assert any(kind == "assistant_turn_failed" for _, kind in prepared[0]["events"])
    with SessionLocal() as db:
        runs = db.scalars(select(ScoreRunModel).where(ScoreRunModel.job_id == job.id).order_by(ScoreRunModel.job_attempt)).all()
        boundaries = [run.judge_checkpoint_provenance["event_boundaries"] for run in runs]
        assert boundaries[0] == boundaries[1] == {str(pair["t1"]): prepared[0]["events"][-1][0]}


@pytest.mark.parametrize("arrival", ["during", "between"])
def test_task2_freezes_its_events_and_the_prior_task1_events(steps, monkeypatch, arrival):
    pair = steps()
    unfinished_turn(pair["t1"])
    unfinished_turn(pair["t2"])
    score_job._handle_score_session(running_job(session_repository.get_session(pair["t1"])))
    job = running_job(session_repository.get_session(pair["t2"]))
    prepared = capture_prepared(monkeypatch)
    objective = capture_objective_inputs(monkeypatch)
    if arrival == "during":
        actual = steps_checkpoint_store.load
        fired = []

        def loaded(*args, **kwargs):
            result = actual(*args, **kwargs)
            if not fired:
                fired.append(True)
                settle(pair["t1"], "completed")
                settle(pair["t2"], "completed")
            return result

        monkeypatch.setattr(steps_checkpoint_store, "load", loaded)
    steps.answers["steps_cards"] = lambda _: Response(500)
    with pytest.raises(RuntimeError, match="^steps_cards_call_failed:"):
        score_job._handle_score_session(job)
    if arrival == "between":
        settle(pair["t1"], "completed")
        settle(pair["t2"], "completed")
    steps.answers["steps_cards"] = card_answer
    score_job._handle_score_session(_set_attempt(job.id, 2))
    assert prepared[0] == prepared[1]
    assert objective[0] == objective[1]
    assert len([row for row in _calls(pair["t2"]) if row.purpose == "steps_judge"]) == 4
    with SessionLocal() as db:
        runs = db.scalars(select(ScoreRunModel).where(ScoreRunModel.job_id == job.id)).all()
        for run in runs:
            assert run.judge_checkpoint_provenance["event_boundaries"] == {
                str(pair["t1"]): prepared[0]["task1_events"][-1][0],
                str(pair["t2"]): prepared[0]["events"][-1][0],
            }


@pytest.mark.parametrize("damage,code", [
    ("legacy", "steps_checkpoint_original_boundary_missing"),
    ("version", "steps_checkpoint_event_boundary_invalid"),
    ("foreign", "steps_checkpoint_event_boundary_invalid"),
])
def test_unknown_original_boundary_refuses_before_another_model_call(steps, damage, code):
    pair = steps()
    job = running_job(session_repository.get_session(pair["t1"]))
    steps.answers["steps_cards"] = lambda _: Response(500)
    with pytest.raises(RuntimeError, match="^steps_cards_call_failed:"):
        score_job._handle_score_session(job)
    with SessionLocal.begin() as db:
        run = db.scalars(select(ScoreRunModel).where(ScoreRunModel.job_id == job.id)).one()
        receipt = dict(run.judge_checkpoint_provenance)
        if damage == "legacy":
            receipt.pop("event_boundaries")
            receipt.pop("event_boundary_version")
        elif damage == "version":
            receipt["event_boundary_version"] = 2
        else:
            receipt["event_boundaries"] = {str(uuid4()): 1}
        run.judge_checkpoint_provenance = receipt
    calls = {row.id for row in _calls(pair["t1"])}
    with pytest.raises(RuntimeError, match="^" + code + "$"):
        score_job._handle_score_session(_set_attempt(job.id, 2))
    assert {row.id for row in _calls(pair["t1"])} == calls


@pytest.mark.parametrize("damage", ["version", "watermark"])
def test_changed_current_boundary_metadata_cannot_publish(steps, monkeypatch, damage):
    from app.services import steps_scoring
    pair = steps()
    job = running_job(session_repository.get_session(pair["t1"]))
    original = steps_scoring._write_cards

    def changed(*args, **kwargs):
        result = original(*args, **kwargs)
        with SessionLocal.begin() as db:
            run = db.scalars(select(ScoreRunModel).where(ScoreRunModel.job_id == job.id)).one()
            receipt = dict(run.judge_checkpoint_provenance)
            if damage == "version":
                receipt["event_boundary_version"] = 2
            else:
                receipt["event_boundaries"] = {str(pair["t1"]): 1000}
            run.judge_checkpoint_provenance = receipt
        return result

    monkeypatch.setattr(steps_scoring, "_write_cards", changed)
    with pytest.raises(RuntimeError, match="^steps_checkpoint_event_boundary_(invalid|mismatch)$"):
        score_job._handle_score_session(job)
    assert _served(pair["t1"]) is None


def test_original_job_boundary_survives_a_failure_with_no_checkpoint_rows(steps, monkeypatch):
    pair = steps()
    unfinished_turn(pair["t1"])
    job = running_job(session_repository.get_session(pair["t1"]))
    prepared = capture_prepared(monkeypatch)
    actual = steps_judging.score_session

    def stopped(*args, **kwargs):
        raise JobRuntimeExceeded("job_runtime_exceeded")

    monkeypatch.setattr(steps_judging, "score_session", stopped)
    with pytest.raises(JobRuntimeExceeded):
        score_job._handle_score_session(job)
    with SessionLocal() as db:
        assert db.scalars(select(Checkpoint).where(Checkpoint.job_id == job.id)).all() == []
    settle(pair["t1"], "failed")
    monkeypatch.setattr(steps_judging, "score_session", actual)
    score_job._handle_score_session(_set_attempt(job.id, 2))
    assert prepared[1] == prepared[0]
    assert len([row for row in _calls(pair["t1"]) if row.purpose == "steps_judge"]) == 4
    assert _served(pair["t1"]) is not None
