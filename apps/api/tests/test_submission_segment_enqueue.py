"""Owner pick, option A: the research segment job is enqueued after the finalization commit, as on main.

The finalization transaction inserts no segment job, in submit and repair mode. The submit and freeze callers
enqueue it after the commit; the repeat-submit repair and the debrief heal enqueue none. The enqueue returns
without a job and without an error when a revoke voided the session after the submit committed.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import delete, event, select
from sqlalchemy.engine import Engine

from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel
from app.models.jobs import JobRunModel
from app.repositories.runtime import session_repository
from app.services import assessment_runs, session_finalization, session_segments
from assessment_run_helpers import freeze_run_time
from session_fixture_writes import save_session_in_status
from test_session_protocol_access import _set_flow_config
from test_submission_finalization import (
    _clear_mirror, _state, _submit, assessment, launched_workspace_session, segment_jobs, wiped,
)

__all__ = ["assessment", "launched_workspace_session", "wiped"]


@contextmanager
def segment_inserts_inside_finalization(monkeypatch):
    """Record each segment job INSERT that runs while finalize_submission runs, its commit included."""
    inside, inserts = [], []
    real = session_finalization.finalize_submission

    def tracked(*args, **kwargs):
        inside.append(True)
        try:
            return real(*args, **kwargs)
        finally:
            inside.pop()

    def record(conn, cursor, statement, parameters, context, executemany):
        if inside and statement.lstrip().startswith("INSERT INTO job_runs") and "annotate_segments" in repr(parameters):
            inserts.append(statement)

    monkeypatch.setattr(session_finalization, "finalize_submission", tracked)
    monkeypatch.setattr("app.api.v1.endpoints.sessions.finalize_submission", tracked)
    event.listen(Engine, "before_cursor_execute", record)
    try:
        yield inserts
    finally:
        event.remove(Engine, "before_cursor_execute", record)


def _drop_segment_jobs() -> None:
    with SessionLocal() as db:
        db.execute(delete(JobRunModel).where(JobRunModel.job_type == "annotate_segments"))
        db.commit()


def _revoke_path(session_id: str) -> str:
    with SessionLocal() as db:
        participant = db.scalars(select(AssessmentParticipantModel).where(
            AssessmentParticipantModel.session_id == session_id)).one()
    return f"/v1/assessment-runs/{participant.run_id}/participants/{participant.id}/revoke"


def test_a_submit_commits_no_segment_job_and_enqueues_one_after_the_commit(client, assessment, monkeypatch) -> None:
    session_id = assessment["session_id"]
    at_enqueue = []
    real = session_segments.enqueue_session_segments

    def enqueue(*args, **kwargs):
        at_enqueue.append(len(segment_jobs(session_id)))
        return real(*args, **kwargs)

    monkeypatch.setattr(session_segments, "enqueue_session_segments", enqueue)
    with segment_inserts_inside_finalization(monkeypatch) as inserts:
        assert _submit(client, assessment).status_code == 200
    assert (inserts, at_enqueue, len(segment_jobs(session_id))) == ([], [0], 1)


def test_a_repeat_submit_repair_enqueues_no_segment_job(client, assessment, monkeypatch) -> None:
    session_id = assessment["session_id"]
    assert _submit(client, assessment).status_code == 200
    _drop_segment_jobs()
    _clear_mirror(session_id)
    with segment_inserts_inside_finalization(monkeypatch) as inserts:
        assert _submit(client, assessment).status_code == 200
    assert _state(session_id)["mirror"][0] is not None
    assert (inserts, segment_jobs(session_id)) == ([], [])


def test_a_repeat_submit_of_a_malformed_snapshot_adds_no_segment_job(client, assessment) -> None:
    """Round 3 Codex finding 2: a submitted, non-cowork assessment with its score job and no segment job."""
    session_id = assessment["session_id"]
    assert _submit(client, assessment).status_code == 200
    _drop_segment_jobs()
    session_repository.set_policy_value(UUID(session_id), tenant_id="tenant_a", key="workspace_runtime", value=None)
    _set_flow_config(session_id, {"flow_config": "steps_v1"})
    before = _state(session_id)
    repeated = _submit(client, assessment)
    assert repeated.status_code == 200, repeated.text
    assert (_state(session_id)["jobs"], segment_jobs(session_id)) == (before["jobs"], [])


def test_the_debrief_heal_commits_no_segment_job(client, assessment, monkeypatch) -> None:
    session_id = assessment["session_id"]
    session = session_repository.get_session(UUID(session_id))
    save_session_in_status(session.model_copy(update={"status": "submitted", "submit_source": "participant"}))
    session = session_repository.get_session(UUID(session_id))
    aged = session.updated_at + timedelta(seconds=assessment_runs.ASSESSMENT_SCORE_HEAL_MIN_SUBMITTED_AGE_SECONDS + 1)
    freeze_run_time(monkeypatch, lambda: aged)
    with segment_inserts_inside_finalization(monkeypatch) as inserts:
        assessment_runs._maybe_enqueue_score_heal(
            session=session, session_id=session.id, tenant_id="tenant_a", candidate_id=session.candidate_id)
    assert len(_state(session_id)["jobs"]) == 1
    assert (inserts, segment_jobs(session_id)) == ([], [])


def test_a_revoke_between_the_submit_commit_and_the_enqueue_leaves_the_submit_200_and_no_segment_job(
    client, admin_headers, assessment, monkeypatch,
) -> None:
    """Submit, then revoke (ruling N1): the submit answers 200; the enqueue finds void and adds nothing."""
    session_id = assessment["session_id"]
    path = _revoke_path(session_id)
    real = session_segments.enqueue_session_segments
    revoked = []

    def revoke_first(*args, **kwargs):
        revoked.append(client.post(path, headers=admin_headers, json={"reason": "Test."}).status_code)
        return real(*args, **kwargs)

    monkeypatch.setattr(session_segments, "enqueue_session_segments", revoke_first)
    submitted = _submit(TestClient(client.app, raise_server_exceptions=False), assessment)
    assert (submitted.status_code, revoked) == (200, [200]), submitted.text
    state = _state(session_id)
    [job_id] = state["jobs"]
    assert state["session"][0] == "void" and state["mirror"][1] == job_id
    assert segment_jobs(session_id) == []


def test_a_failed_enqueue_after_the_commit_fails_the_request_and_keeps_the_submit_as_on_main(
    client, assessment, monkeypatch,
) -> None:
    """On main the enqueue runs after the submission commits and is not guarded: a failure answers 500."""
    session_id = assessment["session_id"]

    def fail(*args, **kwargs):
        raise RuntimeError("segment_enqueue_failed")

    monkeypatch.setattr(session_segments, "enqueue_session_segments", fail)
    submitted = _submit(TestClient(client.app, raise_server_exceptions=False), assessment)
    assert submitted.status_code == 500
    state = _state(session_id)
    [job_id] = state["jobs"]
    assert state["session"][0] == "submitted" and state["mirror"][0] is not None and state["mirror"][1] == job_id
    assert segment_jobs(session_id) == []
