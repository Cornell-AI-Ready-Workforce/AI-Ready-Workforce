"""Item 32, B-S2, A-S2: one transaction finalizes a submission."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from threading import Event
import time
from uuid import UUID

import pytest
from sqlalchemy import delete, event, select, text, update
from sqlalchemy.engine import Engine

from app.db.base import Base
from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel
from app.models.jobs import JobRunModel
from app.models.sessions import SessionModel
from app.repositories import session_clock
from app.repositories.runtime import session_repository
from app.services import assessment_runs, session_finalization, session_timebox
from assessment_run_helpers import freeze_run_time
from session_fixture_writes import save_session_in_status
from test_session_timebox import _expire, launched_workspace_session
from test_slide_defense_submission import _create_submitted_slide_deliverable, _setup_slide_defense_session

__all__ = ["launched_workspace_session"]


@pytest.fixture(autouse=True)
def wiped():
    """Remove every seeded row after the test; the client fixture clears only before a test."""
    try:
        yield
    finally:
        with SessionLocal() as db:
            for table in reversed(Base.metadata.sorted_tables):
                db.execute(table.delete())
            db.commit()


@contextmanager
def fail_on(prefix: str, marker: str = ""):
    """Raise at the database write whose SQL starts with prefix and carries marker: a crash at that write."""
    def check(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().startswith(prefix) and marker in f"{statement} {parameters!r}":
            raise RuntimeError(f"injected_failure:{prefix}")
    event.listen(Engine, "before_cursor_execute", check)
    try:
        yield
    finally:
        event.remove(Engine, "before_cursor_execute", check)


STATUS = ("UPDATE sessions SET status", "")
SUBMITTED_EVENT = ("INSERT INTO event_logs", "session_submitted")
SCORE_JOB = ("INSERT INTO job_runs", "score-session-")
MIRROR = ("UPDATE assessment_participants", "submitted_at")
CHILD = ("INSERT INTO sessions", "")
CHILD_EVENT = ("INSERT INTO event_logs", "defense_session_created")


def _state(session_id: str, tenant_id: str = "tenant_a") -> dict:
    with SessionLocal() as db:
        row = db.get(SessionModel, session_id)
        participant = db.scalars(select(AssessmentParticipantModel).where(
            AssessmentParticipantModel.session_id == session_id)).first()
        return {
            "session": (row.status, row.submit_source, row.final_response, row.policy),
            "events": [item["id"] for item in session_repository.list_events(session_id)],
            "mirror": None if participant is None else (participant.submitted_at, participant.score_job_id),
            "jobs": sorted(db.scalars(select(JobRunModel.id).where(
                JobRunModel.target_id == session_id, JobRunModel.job_type == "score"))),
            "sessions": sorted(db.scalars(select(SessionModel.id).where(SessionModel.tenant_id == tenant_id))),
        }


def _events(session_id: str, event_type: str) -> list[dict]:
    return [item for item in session_repository.list_events(session_id) if item["event_type"] == event_type]


def _assert_no_submit_effect(session_id: str, before: dict) -> None:
    """No submit effect committed: status, job, mirror, defense child and submit events are as before.

    The clock anchor session_timebox_started is an independent, idempotent event that reads also write;
    it may commit before a refused or failed finalization (J9).
    """
    after = _state(session_id)
    assert {key: after[key] for key in after if key != "events"} == {key: before[key] for key in before if key != "events"}
    added = [item["event_type"] for item in session_repository.list_events(session_id) if item["id"] not in before["events"]]
    assert added in ([], ["session_timebox_started"])


@contextmanager
def hold_in(monkeypatch, module, name: str, *, after: bool = False):
    """Pause the first call of module.name before it runs, or after it returns, inside its transaction.

    The call's first argument is its database session; holder receives that backend's pid.
    """
    held, release, holder = Event(), Event(), []
    real = getattr(module, name)

    def paused(db, *args, **kwargs):
        result = real(db, *args, **kwargs) if after else None
        if not holder:
            holder.append(db.scalar(text("SELECT pg_backend_pid()")))
            held.set()
            assert release.wait(timeout=30)
        return result if after else real(db, *args, **kwargs)

    monkeypatch.setattr(module, name, paused)
    try:
        yield held, release, holder
    finally:
        release.set()


def hold_at_mirror(monkeypatch):
    """Pause the first finalization before its participant mirror write, while it holds the session row lock."""
    return hold_in(monkeypatch, session_finalization, "mirror_submission")


def wait_for_lock_waiter(holder: int) -> None:
    """Wait until a backend of this test database waits on a lock that the holder backend holds."""
    blocked = text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
                   " AND :holder = ANY(pg_blocking_pids(pid))")
    for _ in range(100):
        with SessionLocal() as db:
            if db.scalar(blocked, {"holder": holder}):
                return
        time.sleep(0.05)
    raise AssertionError("no connection of this database waits on the holder")


def _assert_finalized(session_id: str, *, source: str, submit_source: str) -> None:
    state = _state(session_id)
    assert state["session"][:2] == ("submitted", submit_source)
    [submitted] = _events(session_id, "session_submitted")
    assert submitted["payload"]["source"] == source
    assert len(_events(session_id, "final_response_captured")) == 1
    [job_id] = state["jobs"]
    submitted_at, score_job_id = state["mirror"]
    assert submitted_at is not None and score_job_id == job_id
    # Manual submit and the freeze side effects enqueue the research segment job after the commit, as on main.
    assert len(segment_jobs(session_id)) == 1


def segment_jobs(session_id: str) -> list[str]:
    with SessionLocal() as db:
        return list(db.scalars(select(JobRunModel.id).where(
            JobRunModel.target_id == session_id, JobRunModel.job_type == "annotate_segments")))


@pytest.fixture()
def assessment(client, launched_workspace_session, request) -> dict:
    from app.services.workers import touch_worker_heartbeat

    touch_worker_heartbeat("submission-finalization-test-worker")
    if getattr(request, "param", "timed") == "untimed":
        session = session_repository.get_session(UUID(launched_workspace_session["session_id"]))
        session_repository.set_policy_value(session.id, tenant_id=session.tenant_id, key="time_limit_minutes", value=None)
    return launched_workspace_session


def _submit(client, assessment: dict):
    return client.post(f"/v1/sessions/{assessment['session_id']}/submit", headers=assessment["headers"], json={})


@pytest.mark.parametrize("assessment", ["timed", "untimed"], indirect=True)
def test_a_crash_before_the_submit_events_leaves_the_session_as_before(client, assessment) -> None:
    """B-S2: before this change the status committed alone and no event followed."""
    session_id = assessment["session_id"]
    before = _state(session_id)
    with fail_on(*SUBMITTED_EVENT), pytest.raises(RuntimeError, match="injected_failure"):
        _submit(client, assessment)
    _assert_no_submit_effect(session_id, before)

    retried = _submit(client, assessment)
    assert retried.status_code == 200, retried.text
    _assert_finalized(session_id, source="candidate_submit", submit_source="participant")


def test_a_crash_before_the_participant_mirror_then_a_retry_sets_the_mirror(client, assessment) -> None:
    """A-S2: before this change the retry returned the submitted session and left submitted_at unset."""
    session_id = assessment["session_id"]
    with fail_on(*MIRROR), pytest.raises(RuntimeError, match="injected_failure"):
        _submit(client, assessment)
    retried = _submit(client, assessment)
    assert retried.status_code == 200, retried.text
    assert _state(session_id)["mirror"][0] is not None
    _assert_finalized(session_id, source="candidate_submit", submit_source="participant")


@pytest.mark.parametrize("write", [STATUS, SUBMITTED_EVENT, SCORE_JOB, MIRROR], ids=["status", "event", "job", "mirror"])
def test_a_crash_at_any_assessment_submit_write_leaves_everything_as_before(client, assessment, write) -> None:
    session_id = assessment["session_id"]
    before = _state(session_id)
    with fail_on(*write), pytest.raises(RuntimeError, match="injected_failure"):
        _submit(client, assessment)
    _assert_no_submit_effect(session_id, before)


@pytest.mark.parametrize("write", [STATUS, CHILD, CHILD_EVENT, SUBMITTED_EVENT], ids=["status", "child", "child_event", "event"])
def test_a_crash_at_any_defense_submit_write_leaves_no_child(
    client, admin_headers, reviewer_headers, candidate_headers, write,
) -> None:
    session_id = _setup_slide_defense_session(client, admin_headers, reviewer_headers)
    deliverable_id = _create_submitted_slide_deliverable(client, candidate_headers, session_id)
    before = _state(session_id)
    with fail_on(*write), pytest.raises(RuntimeError, match="injected_failure"):
        client.post(f"/v1/sessions/{session_id}/submit", headers=candidate_headers,
                    json={"primary_deliverable_id": deliverable_id})
    _assert_no_submit_effect(session_id, before)

    submitted = client.post(f"/v1/sessions/{session_id}/submit", headers=candidate_headers,
                            json={"primary_deliverable_id": deliverable_id})
    assert submitted.status_code == 200, submitted.text
    child = submitted.json()["policy"]["defense_session_id"]
    assert set(_state(session_id)["sessions"]) - set(before["sessions"]) == {child}
    assert [item["payload"] for item in _events(session_id, "defense_session_created")] == [{"defense_session_id": child}]


def test_manual_submit_writes_every_effect(client, assessment) -> None:
    submitted = _submit(client, assessment)
    assert submitted.status_code == 200, submitted.text
    _assert_finalized(assessment["session_id"], source="candidate_submit", submit_source="participant")
    assert submitted.json()["score_job_id"] == _state(assessment["session_id"])["jobs"][0]


def test_the_deadline_freeze_writes_every_effect(client, assessment, monkeypatch) -> None:
    _expire(monkeypatch)
    assert client.get(f"/v1/sessions/{assessment['session_id']}", headers=assessment["headers"]).status_code == 200
    _assert_finalized(assessment["session_id"], source="time_expired_freeze", submit_source="timebox")
    assert len(_events(assessment["session_id"], "session_time_expired")) == 1


def test_the_worker_sweep_writes_every_effect(client, assessment, monkeypatch) -> None:
    from app.core.principal_context import with_principal
    from app.services.job_dispatch import worker_principal_for_tenant
    from app.services.session_timebox_sweep import sweep_current_tenant

    _expire(monkeypatch)
    with with_principal(worker_principal_for_tenant("tenant_a")):
        assert sweep_current_tenant()["submitted"] == 1
    _assert_finalized(assessment["session_id"], source="time_expired_freeze", submit_source="timebox")


def test_a_retry_after_success_adds_no_event_or_job_and_returns_the_same_job(client, assessment) -> None:
    first = _submit(client, assessment)
    second = _submit(client, assessment)
    assert (first.status_code, second.status_code) == (200, 200), second.text
    assert second.json()["score_job_id"] == first.json()["score_job_id"]
    _assert_finalized(assessment["session_id"], source="candidate_submit", submit_source="participant")


def test_two_concurrent_submits_write_one_event_and_one_job(client, assessment, monkeypatch) -> None:
    """The second submit waits on the session row lock while the first holds its effects uncommitted."""
    with hold_at_mirror(monkeypatch) as (held, release, holder), ThreadPoolExecutor(2) as pool:
        first = pool.submit(_submit, client, assessment)
        assert held.wait(timeout=30)
        second = pool.submit(_submit, client, assessment)
        wait_for_lock_waiter(holder[0])
        assert not second.done()
        release.set()
        responses = [first.result(timeout=30), second.result(timeout=30)]
    assert [response.status_code for response in responses] == [200, 409], [response.text for response in responses]
    assert responses[1].json()["detail"] == "candidate_session_mutation_closed"
    _assert_finalized(assessment["session_id"], source="candidate_submit", submit_source="participant")


def _clear_mirror(session_id: str) -> None:
    with SessionLocal() as db:
        db.execute(update(AssessmentParticipantModel).where(AssessmentParticipantModel.session_id == session_id)
                   .values(submitted_at=None, score_job_id=None))
        db.commit()


def _drop_jobs(session_id: str) -> None:
    with SessionLocal() as db:
        db.execute(update(AssessmentParticipantModel).where(AssessmentParticipantModel.session_id == session_id)
                   .values(score_job_id=None))
        db.execute(delete(JobRunModel).where(JobRunModel.target_id == session_id, JobRunModel.job_type == "score"))
        db.commit()


@pytest.mark.parametrize("half_state", [_clear_mirror, _drop_jobs], ids=["mirror", "job"])
def test_a_repeat_submit_repairs_an_older_half_submit(client, assessment, half_state) -> None:
    session_id = assessment["session_id"]
    assert _submit(client, assessment).status_code == 200
    half_state(session_id)
    repeated = _submit(client, assessment)
    assert repeated.status_code == 200, repeated.text
    _assert_finalized(session_id, source="candidate_submit", submit_source="participant")
    assert repeated.json()["score_job_id"] == _state(session_id)["jobs"][0]


def test_the_healer_labels_an_older_submit_without_its_event_as_before(client, assessment, monkeypatch) -> None:
    """An older build committed the status alone. The healer appends time_expired_freeze, the label it always wrote."""
    session_id = assessment["session_id"]
    session = session_repository.get_session(UUID(session_id))
    save_session_in_status(session.model_copy(update={"status": "submitted", "submit_source": "participant"}))
    assert _events(session_id, "session_submitted") == []
    _expire(monkeypatch)
    later = session_clock._now() + timedelta(seconds=session_timebox._RECONCILE_QUIET_SECONDS)
    monkeypatch.setattr(session_clock, "_now", lambda: later)
    assert client.get(f"/v1/sessions/{session_id}", headers=assessment["headers"]).status_code == 200
    _assert_finalized(session_id, source="time_expired_freeze", submit_source="participant")


def test_the_sweep_restores_a_missing_job_after_a_freeze_and_keeps_one_event(client, assessment, monkeypatch) -> None:
    """The sweep heals a frozen session whose events are present and whose job and mirror job id are missing."""
    from app.core.principal_context import with_principal
    from app.services.job_dispatch import worker_principal_for_tenant
    from app.services.session_timebox_sweep import sweep_current_tenant

    session_id = assessment["session_id"]
    _expire(monkeypatch)
    with with_principal(worker_principal_for_tenant("tenant_a")):
        assert sweep_current_tenant()["submitted"] == 1
    _drop_jobs(session_id)
    later = session_clock._now() + timedelta(seconds=session_timebox._RECONCILE_QUIET_SECONDS + 1)
    monkeypatch.setattr(session_clock, "_now", lambda: later)
    with with_principal(worker_principal_for_tenant("tenant_a")):
        sweep_current_tenant()
    _assert_finalized(session_id, source="time_expired_freeze", submit_source="timebox")


def _complete_before_the_lock(monkeypatch, change) -> None:
    """Apply change on another connection after the repeat submit read the row and before it locks it."""
    real = session_finalization.lock_session

    def changed_first(db, *args, **kwargs):
        monkeypatch.setattr(session_finalization, "lock_session", real)
        change()
        return real(db, *args, **kwargs)

    monkeypatch.setattr(session_finalization, "lock_session", changed_first)


def test_a_repeat_submit_on_a_row_scored_after_the_read_returns_its_job(client, assessment, monkeypatch) -> None:
    session_id = assessment["session_id"]
    job_id = _submit(client, assessment).json()["score_job_id"]
    _clear_mirror(session_id)
    jobs = _state(session_id)["jobs"]
    real_get = session_finalization.get_submit_owned_live_score_job
    # The endpoint reads no job, as a retry whose recovery and scoring finish before its lock.
    monkeypatch.setattr("app.api.v1.endpoints.sessions.get_submit_owned_live_score_job", lambda *a, **k: None)

    def score():
        with SessionLocal() as db:
            db.execute(update(SessionModel).where(SessionModel.id == session_id).values(status="scored"))
            db.commit()

    _complete_before_the_lock(monkeypatch, score)
    repeated = _submit(client, assessment)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["score_job_id"] == job_id == str(real_get("tenant_a", session_id=session_id).job_id)
    assert _state(session_id)["jobs"] == jobs


def test_a_repeat_submit_on_a_row_voided_after_the_read_answers_as_a_fresh_request(
    client, admin_headers, assessment, monkeypatch,
) -> None:
    session_id = assessment["session_id"]
    assert _submit(client, assessment).status_code == 200
    _clear_mirror(session_id)
    with SessionLocal() as db:
        participant = db.scalars(select(AssessmentParticipantModel).where(
            AssessmentParticipantModel.session_id == session_id)).one()
    revoke = f"/v1/assessment-runs/{participant.run_id}/participants/{participant.id}/revoke"
    _complete_before_the_lock(monkeypatch, lambda: client.post(revoke, headers=admin_headers, json={"reason": "Test."}))
    repeated = _submit(client, assessment)
    fresh = _submit(client, assessment)
    assert (repeated.status_code, repeated.json()["detail"]) == (fresh.status_code, fresh.json()["detail"])
    assert repeated.status_code == 410, repeated.text


def test_a_crash_at_the_debrief_heal_mirror_leaves_no_job(client, assessment, monkeypatch) -> None:
    """The debrief heal writes the job and the mirror in one transaction (repair mode)."""
    session_id = assessment["session_id"]
    session = session_repository.get_session(UUID(session_id))
    save_session_in_status(session.model_copy(update={"status": "submitted", "submit_source": "participant"}))
    session = session_repository.get_session(UUID(session_id))
    aged = session.updated_at + timedelta(seconds=assessment_runs.ASSESSMENT_SCORE_HEAL_MIN_SUBMITTED_AGE_SECONDS + 1)
    freeze_run_time(monkeypatch, lambda: aged)
    heal = dict(session=session, session_id=session.id, tenant_id="tenant_a", candidate_id=session.candidate_id)
    with fail_on(*MIRROR), pytest.raises(RuntimeError, match="injected_failure"):
        assessment_runs._maybe_enqueue_score_heal(**heal)
    assert _state(session_id)["jobs"] == []
    assessment_runs._maybe_enqueue_score_heal(**heal)
    [job_id] = _state(session_id)["jobs"]
    submitted_at, score_job_id = _state(session_id)["mirror"]
    assert submitted_at is not None and score_job_id == job_id
    # The debrief heal enqueues no segment job, as on main.
    assert segment_jobs(session_id) == []


def test_a_debrief_heal_on_a_row_voided_before_its_lock_answers_as_a_fresh_request(
    client, admin_headers, assessment, monkeypatch,
) -> None:
    """N2: a revoke commits after the heal's checks and before its session lock; the debrief answers 410."""
    session_id = assessment["session_id"]
    session = session_repository.get_session(UUID(session_id))
    save_session_in_status(session.model_copy(update={"status": "submitted", "submit_source": "participant"}))
    aged = session_repository.get_session(UUID(session_id)).updated_at + timedelta(
        seconds=assessment_runs.ASSESSMENT_SCORE_HEAL_MIN_SUBMITTED_AGE_SECONDS + 1)
    freeze_run_time(monkeypatch, lambda: aged)
    with SessionLocal() as db:
        participant = db.scalars(select(AssessmentParticipantModel).where(
            AssessmentParticipantModel.session_id == session_id)).one()
    revoke = f"/v1/assessment-runs/{participant.run_id}/participants/{participant.id}/revoke"
    _complete_before_the_lock(monkeypatch, lambda: client.post(revoke, headers=admin_headers, json={"reason": "Test."}))
    debrief = f"/v1/assessment-sessions/{session_id}/debrief"
    healed = client.get(debrief, headers=assessment["headers"])
    fresh = client.get(debrief, headers=assessment["headers"])
    assert (healed.status_code, healed.json()["detail"]) == (fresh.status_code, fresh.json()["detail"])
    assert healed.status_code == 410, healed.text
    assert _state(session_id)["jobs"] == []
