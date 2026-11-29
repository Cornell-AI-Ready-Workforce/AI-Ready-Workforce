"""Item 32 lock order (J6): a revoke locks the session row, then the participant row, as a submit does.

Submit-first tests hold a submit inside its finalization transaction, after the session row lock and before
the participant mirror. The revoke then starts and must wait on the session row, not take the participant row
first: the old order waited on both sides until the lock timeout. Revoke-first tests (N1) hold a revoke after
it locks both rows; a submit that passed its checks waits, and each pair ends as one serial order.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.principal_context import with_principal
from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel
from app.services import assessment_runs
from app.services.job_dispatch import worker_principal_for_tenant
from test_submission_finalization import (
    _events, _state, _submit, assessment, hold_at_mirror, hold_in, launched_workspace_session, wait_for_lock_waiter,
    wiped,
)

__all__ = ["assessment", "launched_workspace_session", "wiped"]


def _participant(session_id: str) -> AssessmentParticipantModel:
    with SessionLocal() as db:
        return db.scalars(select(AssessmentParticipantModel).where(
            AssessmentParticipantModel.session_id == session_id)).one()


def _while_a_submit_holds_the_session(client, assessment, monkeypatch, revoke):
    with hold_at_mirror(monkeypatch) as (held, release, holder), ThreadPoolExecutor(2) as pool:
        submitted = pool.submit(_submit, client, assessment)
        assert held.wait(timeout=30)
        revoked = pool.submit(revoke)
        wait_for_lock_waiter(holder[0])
        assert not revoked.done()
        release.set()
        return submitted.result(timeout=30), revoked.result(timeout=30)


def _while_a_revoke_holds_the_session(client, assessment, monkeypatch, revoke):
    with hold_in(monkeypatch, assessment_runs, "lock_participant_session_first", after=True) as (
        held, release, holder,
    ), ThreadPoolExecutor(2) as pool:
        revoked = pool.submit(revoke)
        assert held.wait(timeout=30)
        submitted = pool.submit(_submit, TestClient(client.app, raise_server_exceptions=False), assessment)
        wait_for_lock_waiter(holder[0])
        assert not submitted.done()
        release.set()
        return submitted.result(timeout=30), revoked.result(timeout=30)


def _assert_revoke_then_submit(session_id: str, submitted) -> None:
    """Revoke, then submit: the submit answers 410 and writes no job, mirror or submit event."""
    assert submitted.status_code == 410, submitted.text
    state, row = _state(session_id), _participant(session_id)
    assert (state["session"][0], state["jobs"], row.submitted_at, row.score_job_id) == ("void", [], None, None)
    assert row.revoked_at is not None
    assert (len(_events(session_id, "session_submitted")), len(_events(session_id, "session_voided"))) == (0, 1)


def _autorevoke(participant):
    def run():
        with with_principal(worker_principal_for_tenant("tenant_a")):
            return assessment_runs.revoke_assessment_participant(
                tenant_id="tenant_a", run_id=UUID(participant.run_id), participant_id=UUID(participant.id),
                revoked_by_user_id=assessment_runs.ASSESSMENT_AUTOREVOKE_ACTOR_ID,
                reason=assessment_runs.ASSESSMENT_AUTOREVOKE_REASON, only_if_expired=True)
    return run


def test_a_submit_and_an_operator_revoke_end_in_the_serial_order(client, admin_headers, assessment, monkeypatch) -> None:
    session_id = assessment["session_id"]
    participant = _participant(session_id)
    path = f"/v1/assessment-runs/{participant.run_id}/participants/{participant.id}/revoke"
    submitted, revoked = _while_a_submit_holds_the_session(
        client, assessment, monkeypatch, lambda: client.post(path, headers=admin_headers, json={"reason": "Test."}))
    assert (submitted.status_code, revoked.status_code) == (200, 200), (submitted.text, revoked.text)
    # Submit, then revoke: the submit wrote every effect, then the revoke voided the session.
    state, row = _state(session_id), _participant(session_id)
    assert state["session"][0] == "void" and row.revoked_at is not None
    [job_id] = state["jobs"]
    assert row.submitted_at is not None and row.score_job_id == job_id
    assert len(_events(session_id, "session_submitted")) == len(_events(session_id, "session_voided")) == 1


def test_a_submit_and_an_autorevoke_end_in_the_serial_order(client, assessment, monkeypatch) -> None:
    session_id = assessment["session_id"]
    participant = _participant(session_id)
    # The journey expiry is forced, so the autorevoke reaches its session write during the submit.
    monkeypatch.setattr(assessment_runs, "assessment_participant_expired", lambda *args, **kwargs: True)
    submitted, (_, changed) = _while_a_submit_holds_the_session(client, assessment, monkeypatch, _autorevoke(participant))
    assert submitted.status_code == 200, submitted.text
    # Submit, then autorevoke: the autorevoke finds a submitted session and changes nothing.
    state, row = _state(session_id), _participant(session_id)
    assert (changed, state["session"][0], row.revoked_at) == (False, "submitted", None)
    [job_id] = state["jobs"]
    assert row.submitted_at is not None and row.score_job_id == job_id


def test_an_operator_revoke_and_a_later_submit_end_in_the_serial_order(
    client, admin_headers, assessment, monkeypatch,
) -> None:
    """N1: before this change the revoke committed the participant alone; the submit then wrote its job (500)."""
    session_id = assessment["session_id"]
    participant = _participant(session_id)
    path = f"/v1/assessment-runs/{participant.run_id}/participants/{participant.id}/revoke"
    submitted, revoked = _while_a_revoke_holds_the_session(
        client, assessment, monkeypatch, lambda: client.post(path, headers=admin_headers, json={"reason": "Test."}))
    assert revoked.status_code == 200, revoked.text
    _assert_revoke_then_submit(session_id, submitted)


def test_an_autorevoke_and_a_later_submit_end_in_the_serial_order(client, assessment, monkeypatch) -> None:
    session_id = assessment["session_id"]
    participant = _participant(session_id)
    monkeypatch.setattr(assessment_runs, "assessment_participant_expired", lambda *args, **kwargs: True)
    submitted, (_, changed) = _while_a_revoke_holds_the_session(client, assessment, monkeypatch, _autorevoke(participant))
    assert changed is True
    _assert_revoke_then_submit(session_id, submitted)
