from app.core import assessment_runs_common as clock
from assessment_run_helpers import freeze_run_time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, select, text

from app.core.config import get_settings
from app.core.principal_context import get_current_principal, with_principal
from app.db.session import SessionLocal, engine
from app.models.assessments import AssessmentParticipantModel
from app.models.jobs import JobRunModel
from app.models.organizations import OrganizationModel
from app.models.sessions import SessionModel
from app.services import session_timebox, session_timebox_sweep
from app.repositories import session_clock
from app.services.job_dispatch import worker_principal_for_tenant
from app.services.jobs import process_jobs_once
from app.services.score_submission import get_submit_owned_live_score_job
from app.repositories.runtime import session_repository
from test_session_timebox import launched_workspace_session as _launched_workspace_session

launched_workspace_session = _launched_workspace_session


def test_sweep_submits_only_expired_active_sessions_once(client, launched_workspace_session, monkeypatch):
    session_id = launched_workspace_session["session_id"]
    expired = session_repository.get_session(session_id)
    now = datetime.now(timezone.utc) + timedelta(hours=12)
    running = expired.model_copy(update={"id": uuid4()})
    session_repository.save_session(running)
    session_repository.append_events(running.id, [{
        "event_type": "session_started", "occurred_at": now, "payload": {},
    }], producer="session_lifecycle")
    monkeypatch.setattr(session_clock, "_now", lambda: now)
    with with_principal(worker_principal_for_tenant(expired.tenant_id)):
        assert session_timebox_sweep.sweep_current_tenant()["submitted"] == 1
        job = get_submit_owned_live_score_job(expired.tenant_id, session_id=session_id)
        assert job is not None
        assert session_timebox_sweep.sweep_current_tenant()["submitted"] == 0
        assert get_submit_owned_live_score_job(expired.tenant_id, session_id=session_id).job_id == job.job_id
    frozen = session_repository.get_session(session_id)
    assert frozen.status == "submitted"
    assert frozen.submit_source == "timebox"
    assert frozen.final_response
    assert session_repository.get_session(running.id).status == "active"
    assert session_repository.get_session(running.id).submit_source is None
    assert sum(e["event_type"] == "session_submitted" for e in session_repository.list_events(session_id)) == 1
    # Public serialization omits provenance; scoring and other later saves keep it.
    payload = frozen.model_dump()
    payload.update(status="scored", instrument_snapshot=frozen.instrument_snapshot)
    session_repository.save_session(type(frozen).model_validate(payload))
    assert session_repository.get_session(session_id).submit_source == "timebox"


@pytest.mark.parametrize("competitor", ["sweep", "read"])
def test_sweep_races_another_freeze_once(client, launched_workspace_session, monkeypatch, competitor):
    session_id = launched_workspace_session["session_id"]
    now = datetime.now(timezone.utc) + timedelta(hours=12)
    monkeypatch.setattr(session_clock, "_now", lambda: now)
    barrier = Barrier(2)
    finalize = session_timebox._finalize_session

    def synchronized_finalize(*args, **kwargs):
        barrier.wait(timeout=10)
        return finalize(*args, **kwargs)

    monkeypatch.setattr(session_timebox, "_finalize_session", synchronized_finalize)

    def freeze(entry):
        with with_principal(worker_principal_for_tenant("tenant_a")):
            if entry == "read":
                return int(session_timebox.freeze_expired_session_if_due(session_id, tenant_id="tenant_a") is not None)
            return session_timebox_sweep.sweep_current_tenant()["submitted"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(freeze, ["sweep", competitor])) == 1
    assert session_repository.get_session(session_id).submit_source == "timebox"
    assert sum(e["event_type"] == "session_submitted" for e in session_repository.list_events(session_id)) == 1
    with SessionLocal() as db:
        jobs = db.scalars(select(JobRunModel).where(JobRunModel.job_type == "score", JobRunModel.target_id == session_id)).all()
        assert len(jobs) == 1


@pytest.mark.parametrize("submit_source", ["timebox", "autorevoke"])
def test_sweep_retries_interrupted_scoring_enqueue(client, launched_workspace_session, monkeypatch, caplog, submit_source):
    from session_fixture_writes import submit_like_an_older_build

    session_id = launched_workspace_session["session_id"]
    now = datetime.now(timezone.utc) + timedelta(hours=12)
    monkeypatch.setattr(session_clock, "_now", lambda: now)

    with with_principal(worker_principal_for_tenant("tenant_a")):
        with monkeypatch.context() as patch:
            patch.setattr(session_repository, "submit", submit_like_an_older_build(session_repository.submit))
            assert session_timebox_sweep.sweep_current_tenant() == {"submitted": 0, "failures": 1}
        with SessionLocal() as db:
            db.get(SessionModel, session_id).submit_source = submit_source
            db.commit()
        now += timedelta(seconds=61)
        assert session_timebox_sweep.sweep_current_tenant() == {"submitted": 0, "failures": 0}
        assert get_submit_owned_live_score_job("tenant_a", session_id=session_id) is not None
    warning = next(record for record in caplog.records if record.name == session_timebox_sweep.logger.name)
    assert warning.levelname == "WARNING"
    assert session_id in warning.message
    assert "Traceback" in warning.exc_text
    assert "injected_crash_after_status_write" not in warning.exc_text
    assert sum(e["event_type"] == "session_submitted" for e in session_repository.list_events(session_id)) == 1


def test_enqueued_sweep_deduplicates_and_dispatches_under_stored_tenant(client, launched_workspace_session, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(session_clock, "_now", lambda: now + timedelta(hours=12))
    monkeypatch.setattr(get_settings(), "session_timebox_sweep_interval_seconds", 30.0)
    barrier = Barrier(2)

    def enqueue():
        barrier.wait(timeout=10)
        return session_timebox_sweep.enqueue_session_timebox_sweep_jobs(now=now)

    with SessionLocal() as db:
        tenants = set(db.scalars(select(OrganizationModel.id)))
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(lambda _: enqueue(), range(2))) == len(tenants)
    with SessionLocal() as db:
        jobs = db.scalars(select(JobRunModel).where(JobRunModel.job_type == "session_timebox_sweep")).all()
        assert {job.tenant_id for job in jobs} == tenants
        for job in jobs:
            job.request_payload = {"tenant_id": "untrusted_other_tenant"}
        db.commit()
    principals = []
    sweep = session_timebox_sweep.sweep_current_tenant

    def tracked_sweep():
        principals.append(get_current_principal())
        return sweep()

    monkeypatch.setattr(session_timebox_sweep, "sweep_current_tenant", tracked_sweep)
    for _ in tenants:
        assert process_jobs_once(worker_id="timebox-test")
    assert {p.tenant_id for p in principals} == tenants
    assert all(p.actor_type == "worker" for p in principals)
    with SessionLocal() as db:
        jobs = db.scalars(select(JobRunModel).where(JobRunModel.job_type == "session_timebox_sweep")).all()
        assert all(job.status == "completed" for job in jobs)
        assert sum(job.result_payload["submitted"] for job in jobs) == 1
    assert session_timebox_sweep.enqueue_session_timebox_sweep_jobs(now=now) == 0
    assert session_timebox_sweep.enqueue_session_timebox_sweep_jobs(now=now + timedelta(seconds=30)) == len(tenants)
    with SessionLocal() as db:
        jobs = db.scalars(select(JobRunModel).where(JobRunModel.job_type == "session_timebox_sweep")).all()
        assert len(jobs) == len(tenants)
        assert all(job.attempt_count == 1 for job in jobs)
        assert all(job.max_attempts == 1 + get_settings().worker_max_attempts_default for job in jobs)


def test_sweep_queue_reuses_one_row_per_active_tenant(client):
    from app.services.org_directory import ensure_organization

    ensure_organization("inactive_sweep_org")
    with SessionLocal() as db:
        db.get(OrganizationModel, "inactive_sweep_org").status = "suspended"
        db.commit()
        tenants = set(db.scalars(select(OrganizationModel.id).where(OrganizationModel.status == "active")))
    now = datetime.now(timezone.utc)
    for cycle in range(8):
        assert session_timebox_sweep.enqueue_session_timebox_sweep_jobs(now=now + timedelta(hours=cycle)) == len(tenants)
        with SessionLocal() as db:
            jobs = db.scalars(select(JobRunModel).where(JobRunModel.job_type == "session_timebox_sweep")).all()
            assert len(jobs) == len(tenants)
            assert {job.tenant_id for job in jobs} == tenants
            for job in jobs:
                job.status = "completed"
                job.attempt_count += 1
            db.commit()


def test_sweep_filters_previews_missing_deadlines_and_existing_score_jobs_in_sql(client, launched_workspace_session, monkeypatch):
    template = session_repository.get_session(launched_workspace_session["session_id"])
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(session_clock, "_now", lambda: now)
    with SessionLocal() as db:
        db.get(AssessmentParticipantModel, template.policy["assessment_participant_id"]).is_preview = True
        db.commit()
    session_repository.append_events(template.id, [{
        "event_type": "session_timebox_started", "occurred_at": now, "payload": {},
    }], producer="session_lifecycle")

    def session(*, limit=1, started=True, preview=False, deferred=False, status="active", source=None, mode="assessment"):
        row = template.model_copy(update={
            "id": uuid4(), "policy": {"time_limit_minutes": limit, "assessment_mode": mode}, "is_preview": preview,
            "status": status, "submit_source": source,
        })
        session_repository.save_session(row)
        # Past the one-minute limit, before the tour hard cap.
        events = [{"event_type": "session_started", "occurred_at": now - timedelta(minutes=2), "payload": {}}] if started else []
        if deferred:
            events.append({"event_type": "session_timebox_tour_deferred", "payload": {}})
        if events:
            session_repository.append_events(row.id, events, producer="session_lifecycle")
        return str(row.id)

    expected = {session(), session(mode=None), session(status="submitted", source="timebox"), session(status="submitted", source="autorevoke", limit=45),
                session(limit=3_600_000_000), session(limit=10**15)}
    for mode in (None, "practice"):
        for source in ("timebox", "autorevoke"):
            session(status="submitted", source=source, mode=mode)
    session(limit=3)
    for limit in (None, 0, -1, "45", True, 1.5):
        session(limit=limit)
    session(started=False)
    session(preview=True)
    session(deferred=True)
    session(status="submitted", source="participant")
    session(status="submitted", source="run_close")
    for status in ("pending", "running", "retrying", "completed", "failed_permanent"):
        session_id = session(status="submitted", source="timebox")
        with SessionLocal() as db:
            db.add(JobRunModel(
                id=str(uuid4()), tenant_id="tenant_a", created_by="test", job_type="score",
                target_type="session", target_id=session_id, status=status, request_payload={},
            ))
            db.commit()
    visited = []
    monkeypatch.setattr(session_timebox_sweep, "freeze_expired_session_if_due", lambda session_id, **kwargs: visited.append(session_id))
    with with_principal(worker_principal_for_tenant("tenant_a")):
        assert session_timebox_sweep.sweep_current_tenant() == {"submitted": 0, "failures": 0}
    assert str(template.id) not in visited
    assert set(visited) == expected


@pytest.mark.parametrize("generic", [False, True], ids=["custom_plan", "generic_plan"])
def test_sweep_uses_partial_index_in_both_plan_modes(client, launched_workspace_session, monkeypatch, generic):
    from scripts.scale_plans import explain_statement, nodes, peak_node_work

    session = session_repository.get_session(launched_workspace_session["session_id"])
    now = datetime.now(timezone.utc) + timedelta(hours=12)
    monkeypatch.setattr(session_clock, "_now", lambda: now)
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO sessions
            (id, tenant_id, task_family_id, candidate_id, status, is_preview, policy,
             config_snapshot, instrument_snapshot, instrument_case_id, instrument_case_title,
             instrument_assessment_format, created_at, updated_at)
            SELECT gen_random_uuid()::text, 'tenant_a', :family, 'history', 'scored', false,
                   '{}'::json, '{}'::json, '{}'::json, :case, :title, :format, now(), now()
            FROM generate_series(1, 2000)"""), {"family": str(session.task_family_id),
                "case": session.instrument_snapshot['case']['id'], "title": session.instrument_snapshot['case']['title'],
                "format": session.instrument_snapshot['case']['assessment_format']})
        conn.execute(text("ANALYZE sessions"))
    captured = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("SELECT sessions.id \nFROM sessions"):
            captured.append({"sql": statement, "parameters": parameters,
                             "settings": {"app.current_tenant_id": "tenant_a", "plan_cache_mode": "force_custom_plan"}})

    monkeypatch.setattr(session_timebox_sweep, "freeze_expired_session_if_due", lambda *args, **kwargs: None)
    event.listen(engine, "before_cursor_execute", capture)
    try:
        with with_principal(worker_principal_for_tenant("tenant_a")):
            session_timebox_sweep.sweep_current_tenant()
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert len(captured) == 1
    plan = explain_statement(engine, captured[0], generic=generic)["Plan"]
    assert "ix_sessions_timebox_sweep" in {node.get("Index Name") for node in nodes(plan)}
    assert peak_node_work(plan) <= 8


def test_sweep_job_records_session_failures_without_failing_the_job(client, launched_workspace_session, monkeypatch):
    now = datetime.now(timezone.utc) + timedelta(hours=12)
    monkeypatch.setattr(session_clock, "_now", lambda: now)
    good_id = launched_workspace_session["session_id"]
    bad = session_repository.get_session(good_id).model_copy(update={"id": UUID(int=0)})
    session_repository.save_session(bad)
    session_repository.append_events(bad.id, [{
        "event_type": "session_started", "occurred_at": now - timedelta(hours=12), "payload": {},
    }], producer="session_lifecycle")
    freeze = session_timebox_sweep.freeze_expired_session_if_due

    def unavailable(session_id, **kwargs):
        if session_id == str(bad.id):
            raise RuntimeError("unavailable")
        return freeze(session_id, **kwargs)

    monkeypatch.setattr(session_timebox_sweep, "freeze_expired_session_if_due", unavailable)
    session_timebox_sweep.enqueue_session_timebox_sweep_jobs()
    assert process_jobs_once(worker_id="timebox-test")
    with SessionLocal() as db:
        job = db.scalar(select(JobRunModel).where(JobRunModel.job_type == "session_timebox_sweep", JobRunModel.tenant_id == "tenant_a"))
        assert job.status == "completed"
        assert job.result_payload == {"submitted": 1, "failures": 1}
        assert job.error_code is None
    assert session_repository.get_session(good_id).status == "submitted"
    assert session_repository.get_session(bad.id).status == "active"


def test_rescheduled_sweep_retries_list_failure_with_a_fresh_delay(client, monkeypatch):
    def unavailable():
        raise RuntimeError("session_list_unavailable")

    session_timebox_sweep.enqueue_session_timebox_sweep_jobs()
    with SessionLocal() as db:
        job = db.scalar(select(JobRunModel).where(JobRunModel.job_type == "session_timebox_sweep", JobRunModel.tenant_id == "tenant_a"))
        job.attempt_count = 1400
        job.max_attempts = 1400 + get_settings().worker_max_attempts_default
        db.commit()
    monkeypatch.setattr(session_timebox_sweep, "sweep_current_tenant", unavailable)
    assert process_jobs_once(worker_id="timebox-test")
    with SessionLocal() as db:
        job = db.scalar(select(JobRunModel).where(JobRunModel.job_type == "session_timebox_sweep", JobRunModel.tenant_id == "tenant_a"))
        assert job.status == "retrying"
        assert job.attempt_count == 1401
        assert (job.next_attempt_at - job.updated_at).total_seconds() == get_settings().worker_retry_base_seconds


def test_sweep_session_list_failure_raises(client, monkeypatch):
    def unavailable():
        raise RuntimeError("session_list_unavailable")

    monkeypatch.setattr(session_timebox_sweep, "get_session_for_current_tenant", unavailable)
    with with_principal(worker_principal_for_tenant("tenant_a")):
        with pytest.raises(RuntimeError, match="session_list_unavailable"):
            session_timebox_sweep.sweep_current_tenant()


def test_timeboxed_dry_run_does_not_freeze_or_persist_tour_clock(client, launched_workspace_session, monkeypatch):
    from app.repositories import session_clock
    from app.services.assessment_autorevoke import sweep_expired_assessment_participants
    from app.models.jobs import JobRunModel

    session_id = UUID(launched_workspace_session["session_id"])
    before = session_repository.get_session(session_id)
    events = session_repository.list_events(session_id)
    future = clock._now() + timedelta(hours=25)
    freeze_run_time(monkeypatch, lambda: future)
    monkeypatch.setattr(session_clock, "_now", lambda: future)
    assert sweep_expired_assessment_participants(dry_run=True) == 0
    assert session_repository.get_session(session_id) == before
    assert session_repository.list_events(session_id) == events
    with SessionLocal() as db:
        assert db.scalar(select(JobRunModel.id)) is None


def test_pause_wins_before_expired_submit_lock(client, launched_workspace_session, monkeypatch):
    from test_session_timebox import _deadline

    key = launched_workspace_session["session_id"]
    deadline = _deadline(client, launched_workspace_session)
    monkeypatch.setattr(session_clock, "_now", lambda: deadline)
    submit = session_repository.submit

    def pause_first(*args, **kwargs):
        session_repository.append_events(key, [{
            "event_type": "session_timebox_paused", "occurred_at": deadline - timedelta(seconds=1),
        }], producer="session_lifecycle")
        return submit(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(session_repository, "submit", pause_first)
        assert session_timebox.freeze_expired_session_if_due(key, tenant_id="tenant_a") is None
    assert session_repository.get_session(key).status == "active"
    assert not any(row["event_type"] == "session_time_expired" for row in session_repository.list_events(key))
    with with_principal(worker_principal_for_tenant("tenant_a")):
        assert session_timebox_sweep.sweep_current_tenant()["submitted"] == 0
    frozen = session_timebox.finalize_session_for_run_close(key, tenant_id="tenant_a")
    assert frozen.submit_source == "run_close"


@pytest.mark.parametrize("hint", [True, False])
def test_sweep_starts_deferred_timer_before_limit(client, launched_workspace_session, monkeypatch, hint):
    template = session_repository.get_session(launched_workspace_session["session_id"])
    row = template.model_copy(update={"id": uuid4(), "policy": {"time_limit_minutes": 45}})
    session_repository.save_session(row)
    start = datetime.now(timezone.utc)
    now = start + timedelta(seconds=30 if hint else session_clock.TIMEBOX_TOUR_HARD_CAP_SECONDS)
    monkeypatch.setattr(session_clock, "_now", lambda: now)
    session_repository.append_events(row.id, [
        {"event_type": "session_started", "occurred_at": start, "payload": {"source": "preflight_accepted"}},
        {"event_type": "session_timebox_tour_deferred", "occurred_at": start, "payload": {}},
    ], producer="session_lifecycle")
    if hint:
        session_repository.append_events(row.id, [{
            "event_type": "cowork_tour_terminated", "occurred_at": now, "payload": {"reason": "skipped"},
        }], producer="session_ingest")
    with with_principal(worker_principal_for_tenant(row.tenant_id)):
        assert session_timebox_sweep.sweep_current_tenant()["failures"] == 0
        visited = []
        monkeypatch.setattr(session_timebox_sweep, "freeze_expired_session_if_due",
                            lambda key, **kwargs: visited.append(key))
        session_timebox_sweep.sweep_current_tenant()
        assert str(row.id) not in visited
    anchors = [e for e in session_repository.list_events(row.id) if e["event_type"] == "session_timebox_started"]
    assert len(anchors) == 1
    assert session_clock.session_timebox_anchor(row, persist=False) == now
