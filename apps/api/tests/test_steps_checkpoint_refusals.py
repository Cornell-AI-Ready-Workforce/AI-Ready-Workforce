"""Checkpoint refusal causes fresh judging; stale workers never reuse or publish."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from aiw_scoring.engine_runner import Response
from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.models.events import EventLogModel
from app.models.sessions import SessionModel
from app.models.judge_checkpoints import StepsJudgeCheckpointModel as Checkpoint
from app.models.workspace import CandidateWorkspaceArtifactRevisionModel as Revision
from app.models.workspace import CandidateWorkspaceMessageModel as Message
from app.repositories.runtime import session_repository
from app.services import score_job, steps_scoring
from app.services.steps_smoke_transport import card_answer
from test_score_results_columns import running_job
from test_steps_score_job import _calls, _served
from test_steps_score_job import steps as steps
from test_steps_score_job_attempts import _set_attempt


def failed_attempt(steps):
    pair = steps()
    job = running_job(session_repository.get_session(pair["t1"]))
    steps.answers["steps_cards"] = lambda _: Response(500)
    with pytest.raises(RuntimeError, match="^steps_cards_call_failed:"):
        score_job._handle_score_session(job)
    return pair, job


@pytest.mark.parametrize("change,code", [
    ("revision", "steps_checkpoint_binding_mismatch"),
    ("message", "steps_checkpoint_binding_mismatch"),
    ("pin", "steps_checkpoint_binding_mismatch"),
    ("version", "steps_checkpoint_version_mismatch"),
    ("damage", "steps_checkpoint_payload_damaged"),
    ("unknown", "steps_checkpoint_payload_invalid"),
    ("manifest", "steps_checkpoint_binding_damaged"),
    ("binding_version", "steps_checkpoint_binding_version_mismatch"),
    ("source", "steps_checkpoint_source_mismatch"),
])
def test_refused_checkpoint_is_replaced_after_fresh_judging(steps, change, code, caplog, monkeypatch):
    pair, job = failed_attempt(steps)
    with SessionLocal.begin() as db:
        if change == "revision":
            row = db.scalars(select(Revision).where(Revision.session_id == str(pair["t1"]))).first()
            values = {column.key: getattr(row, column.key) for column in row.__mapper__.column_attrs}
            values.update(revision_id=str(uuid4()), revision_number=100, content=row.content + "\nChanged evidence.")
            db.add(Revision(**values))
        elif change == "message":
            row = db.scalars(select(Message).where(Message.session_id == str(pair["t1"]))).first()
            row.body += row.body
        for row in db.scalars(select(Checkpoint).where(Checkpoint.job_id == job.id)):
            if change == "version":
                row.payload_version = 2
            elif change == "manifest":
                row.binding_manifest = []
            elif change == "binding_version":
                row.binding_manifest = {**row.binding_manifest, "version": row.binding_manifest["version"] + 1}
            elif change == "source":
                row.source_job_attempt += 1
            elif change in {"damage", "unknown"}:
                row.payload = {**row.payload, "notes": "PRIVATE-CHECKPOINT-MARKER"}
                if change == "unknown":
                    from aiw_scoring.engine_api import checkpoint_digest
                    row.payload_sha256 = checkpoint_digest(row.payload)
    if change == "pin":
        monkeypatch.setattr(get_settings(), "git_sha", "a" * 16)
    steps.answers["steps_cards"] = card_answer
    score_job._handle_score_session(_set_attempt(job.id, 2))
    assert len([row for row in _calls(pair["t1"]) if row.purpose == "steps_judge"]) == 8
    assert code in caplog.text and "PRIVATE-CHECKPOINT-MARKER" not in caplog.text
    assert _served(pair["t1"]) is not None
    with SessionLocal() as db:
        assert db.scalars(select(Checkpoint).where(Checkpoint.job_id == job.id)).all() == []


@pytest.mark.parametrize("change", ["owner", "status", "attempt"])
def test_superseded_attempt_cannot_reuse_checkpoint(steps, change):
    pair, job = failed_attempt(steps)
    claimed = _set_attempt(job.id, 2)
    with SessionLocal.begin() as db:
        current = db.get(JobRunModel, job.id)
        if change == "owner":
            current.lease_owner = "replacement-worker"
        elif change == "status":
            current.status = "retrying"
        elif change == "attempt":
            current.attempt_count = 3
    before = len(_calls(pair["t1"]))
    with pytest.raises(RuntimeError, match="^score_attempt_superseded$"):
        score_job._handle_score_session(claimed)
    assert len(_calls(pair["t1"])) == before and _served(pair["t1"]) is None


@pytest.mark.parametrize("point", ["validate", "publish"])
def test_lost_owner_cannot_write_a_checkpoint_or_publish(steps, monkeypatch, point):
    pair = steps()
    job = running_job(session_repository.get_session(pair["t1"]))
    if point == "validate":
        original = steps.answers["steps_judge"]
        def stale(body):
            with SessionLocal.begin() as db:
                db.get(JobRunModel, job.id).lease_owner = "replacement-worker"
            return original(body)
        steps.answers["steps_judge"] = stale
    else:
        original = steps_scoring._write_cards
        def stale(*args, **kwargs):
            result = original(*args, **kwargs)
            with SessionLocal.begin() as db:
                db.get(JobRunModel, job.id).lease_owner = "replacement-worker"
            return result
        monkeypatch.setattr(steps_scoring, "_write_cards", stale)
    with pytest.raises(RuntimeError, match="^score_attempt_superseded$"):
        score_job._handle_score_session(job)
    assert _served(pair["t1"]) is None
    with SessionLocal() as db:
        rows = db.scalars(select(Checkpoint).where(Checkpoint.job_id == job.id)).all()
        assert len(rows) == (0 if point == "validate" else 4)


def test_changed_evidence_during_cards_cannot_publish(steps, monkeypatch):
    pair = steps()
    job = running_job(session_repository.get_session(pair["t1"]))
    original = steps_scoring._write_cards
    def changed(*args, **kwargs):
        result = original(*args, **kwargs)
        with SessionLocal.begin() as db:
            row = db.scalars(select(Revision).where(Revision.session_id == str(pair["t1"]))).first()
            row.content = None
        return result
    monkeypatch.setattr(steps_scoring, "_write_cards", changed)
    with pytest.raises(RuntimeError, match="^steps_checkpoint_input_changed$"):
        score_job._handle_score_session(job)
    assert _served(pair["t1"]) is None


def test_another_job_scoring_the_session_prevents_late_publication(steps, monkeypatch):
    from app.services.score_run import get_current_score_run
    pair = steps()
    session = session_repository.get_session(pair["t1"])
    job, replacement = running_job(session), running_job(session)
    original = steps_scoring._write_cards

    def complete_replacement(*args, **kwargs):
        monkeypatch.setattr(steps_scoring, "_write_cards", original)
        score_job._handle_score_session(replacement)
        return original(*args, **kwargs)

    monkeypatch.setattr(steps_scoring, "_write_cards", complete_replacement)
    with pytest.raises(RuntimeError, match="^score_attempt_superseded$"):
        score_job._handle_score_session(job)
    assert get_current_score_run(tenant_id=job.tenant_id, session_id=str(pair["t1"]))["job_id"] == replacement.id


def test_changed_task1_feedback_identity_with_identical_text_refuses_reuse(steps, caplog):
    pair = steps()
    score_job._handle_score_session(running_job(session_repository.get_session(pair["t1"])))
    job = running_job(session_repository.get_session(pair["t2"]))
    steps.answers["steps_cards"] = lambda _: Response(500)
    with pytest.raises(RuntimeError, match="^steps_cards_call_failed:"):
        score_job._handle_score_session(job)
    with SessionLocal.begin() as db:
        event = db.scalars(select(EventLogModel).where(EventLogModel.session_id == str(pair["t1"]),
            EventLogModel.event_type == "feedback_instance_served")).one()
        session = db.get(SessionModel, str(pair["t1"]))
        replacement = str(uuid4())
        session.feedback_instance_content = {**session.feedback_instance_content,
            replacement: session.feedback_instance_content[event.payload["instance_id"]]}
        event.payload = {**event.payload, "instance_id": replacement}
    steps.answers["steps_cards"] = card_answer
    score_job._handle_score_session(_set_attempt(job.id, 2))
    assert len([row for row in _calls(pair["t2"]) if row.purpose == "steps_judge"]) == 8
    assert "steps_checkpoint_binding_mismatch" in caplog.text


@pytest.mark.parametrize("cleanup", ["permanent", "retention", "job"])
def test_checkpoint_cleanup_preserves_run_provenance(steps, cleanup):
    from app.services.raw_content_retention import purge_feedback_content
    from app.services.score_job_lifecycle import _clear_score_input_after_terminal_fields
    from app.models.entities import ScoreRunModel
    pair, job = failed_attempt(steps)
    with SessionLocal.begin() as db:
        if cleanup == "permanent":
            row = db.get(JobRunModel, job.id)
            row.status = "failed_permanent"
            row.result_payload = {}
            _clear_score_input_after_terminal_fields(db, row, datetime.now(UTC))
        elif cleanup == "retention":
            purge_feedback_content(db, tenant_id=job.tenant_id, session_id=str(pair["t1"]))
        else:
            # Job deletion is a separate cascade from raw-evidence retention.
            db.delete(db.get(JobRunModel, job.id))
    with SessionLocal() as db:
        assert db.scalars(select(Checkpoint).where(Checkpoint.job_id == job.id)).all() == []
        source = db.scalars(select(ScoreRunModel).where(ScoreRunModel.session_id == str(pair["t1"]))).one()
        assert len(source.judge_checkpoint_provenance["dimensions"]) == 4
