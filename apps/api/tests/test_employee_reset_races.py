"""Pause the worker or request at the read that can go stale before the locked write."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.principal_context import PrincipalContext, with_principal
from app.core.security import issue_access_token
from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel as Participant
from app.models.events import AuditLogModel, EventLogModel
from app.models.organizations import TenantConfigModel
from app.models.sessions import SessionModel
from app.repositories import session_clock
from app.repositories.sqlalchemy_repositories import SQLAlchemySessionRepository
from app.services import assessment_runs as runs, assessment_runs_entry, assessment_runs_records, session_timebox
from app.services.assessment_autorevoke import sweep_expired_assessment_participants as sweep
from app.services.assessment_runs_records import _participant_payload_from_row
from app.services.org_directory import ensure_membership, ensure_user
from assessment_run_helpers import interrupt_autorevoke
from test_employee_reset import WRITE, accept_start, age_launch, close_unstarted, launch, open_link, pair
from test_ws23_shared_tier import database_rows

__all__ = ["pair"]


def reset(client, headers, pair):
    response = client.post(pair.path, headers=headers, json=WRITE)
    assert response.status_code == 200, response.text
    return response.json()


def post_event(client, tab, kind, **payload):
    return client.post(
        f"/v1/sessions/{tab['session_id']}/events",
        headers={"Authorization": f"Bearer {tab['access_token']}"},
        json={"events": [{"event_type": kind, "payload": payload}]},
    )


def start_and_skip_tour(client, tab):
    accept_start(client, tab)
    skipped = post_event(client, tab, "cowork_tour_terminated", reason="skipped")
    assert skipped.status_code == 202, skipped.text


@pytest.mark.parametrize("entry", ["sweep", "request", "return"])
def test_stale_journey_cannot_submit_reset_task(client, operator_headers, pair, monkeypatch, entry):
    tab = open_link(client, pair)
    age_launch(pair)
    freeze = session_timebox.freeze_expired_session_if_due
    interrupted = []

    def after_read(*args, **kwargs):
        if kwargs.get("journey_expired") and not interrupted:
            interrupted.append(True)
            reset(client, operator_headers, pair)
            start_and_skip_tour(client, tab)
        return freeze(*args, **kwargs)

    monkeypatch.setattr(session_timebox, "freeze_expired_session_if_due", after_read)
    if entry == "sweep":
        assert sweep() == 0
    elif entry == "request":
        post_event(client, tab, "candidate_preflight_acknowledged")
    else:
        with SessionLocal() as db:
            snapshot = _participant_payload_from_row(db.get(Participant, pair.participant))
        with with_principal(PrincipalContext(tenant_id=pair.tenant, user_id="fixture", actor_type="staff")):
            assessment_runs_entry.freeze_before_autorevoke(snapshot)
    assert interrupted
    with SessionLocal() as db:
        session = db.get(SessionModel, tab["session_id"])
        assert (session.status, session.submit_source) == ("active", None)
        row = db.get(Participant, pair.participant)
        assert row.revoked_at is row.submitted_at is row.score_job_id is None
        assert db.scalar(select(EventLogModel.id).filter_by(session_id=session.id, event_type="session_submitted")) is None


@pytest.mark.parametrize("cause", ["journey", "timer"])
def test_return_freezes_at_either_deadline(client, pair, monkeypatch, cause):
    tab = open_link(client, pair)
    start_and_skip_tour(client, tab)
    if cause == "journey":
        age_launch(pair)
    else:
        later = datetime.now(timezone.utc) + timedelta(hours=1)
        monkeypatch.setattr(session_clock, "_now", lambda: later)
    with SessionLocal() as db:
        snapshot = _participant_payload_from_row(db.get(Participant, pair.participant))
    with with_principal(PrincipalContext(tenant_id=pair.tenant, user_id="fixture", actor_type="staff")):
        assessment_runs_entry.freeze_before_autorevoke(snapshot)
    with SessionLocal() as db:
        session = db.get(SessionModel, tab["session_id"])
        assert (session.status, session.submit_source) == ("submitted", "autorevoke")


def test_staff_revocation_supersedes_closure(client, operator_headers, pair):
    session = close_unstarted(client, pair)
    with SessionLocal.begin() as db:
        db.get(TenantConfigModel, pair.tenant).portal_features = ["dashboard", "team", "assessments"]
    ensure_user("legacy_admin", email="admin@fixtures.test")
    ensure_membership(organization_id=pair.tenant, user_id="legacy_admin", role="admin")
    token = issue_access_token(role="admin", user_id="legacy_admin", tenant_id=pair.tenant)
    url = f"/v1/assessment-runs/{pair.run}/participants/{pair.participant}/revoke"
    for reason in ("left the company", "retry"):
        response = client.post(url, headers={"Authorization": f"Bearer {token.access_token}"}, json={"reason": reason})
        assert response.status_code == 200, response.text
    with SessionLocal() as db:
        row = db.get(Participant, pair.participant)
        assert (row.revoked_by_user_id, row.revoke_reason) == ("legacy_admin", "left the company")
        records = db.scalars(select(AuditLogModel).filter_by(action="revoke", resource_id=row.id)
                             .order_by(AuditLogModel.created_at))
        assert [(r.actor_role, r.metadata_json["reason"]) for r in records] == [
            ("system", "autorevoke_24h"), ("admin", "left the company"),
        ]
        db.scalars(select(EventLogModel).filter_by(session_id=session, event_type="session_voided")).one()
    before = database_rows()
    refused = client.post(pair.path, headers=operator_headers, json=WRITE)
    assert refused.status_code == 409 and refused.json()["error_code"] == "employee_task_unavailable"
    assert database_rows() == before


@pytest.mark.parametrize("status", ["void", "submitted", "scored", "completed"])
def test_late_start_refused_on_locked_session(client, operator_headers, pair, monkeypatch, status):
    tab = open_link(client, pair)
    append = SQLAlchemySessionRepository.append_candidate_preflight_events

    def close_before_append(*args, **kwargs):
        if status == "void":
            age_launch(pair)
            assert sweep() == 1
        else:
            with SessionLocal.begin() as db:
                db.get(SessionModel, tab["session_id"]).status = status
        return append(*args, **kwargs)

    monkeypatch.setattr(SQLAlchemySessionRepository, "append_candidate_preflight_events", close_before_append)
    response = post_event(client, tab, "candidate_preflight_acknowledged")
    assert response.status_code == (410 if status == "void" else 409), response.text
    with SessionLocal() as db:
        assert db.scalar(select(EventLogModel.id).where(
            EventLogModel.session_id == tab["session_id"],
            EventLogModel.event_type.in_(["session_started", "candidate_preflight_acknowledged"]),
        )) is None
    if status == "void":
        reset(client, operator_headers, pair)
        assert launch(client, pair, 200) == tab["session_id"]


@pytest.mark.parametrize("renew", [True, False])
def test_expiring_launch_uses_locked_metadata(client, operator_headers, pair, monkeypatch, renew):
    session = launch(client, pair)
    update = runs._update_active_participant
    expired = datetime.now(timezone.utc) + timedelta(days=15)
    original = runs._now
    changes = []

    def after_read(*args, **kwargs):
        patch.setattr(runs, "_now", original)
        if renew:
            changes.append(reset(client, operator_headers, pair))
        else:
            with SessionLocal.begin() as db:
                row = db.get(Participant, pair.participant)
                row.launch_expires_at = original() - timedelta(minutes=1)
                row.launch_metadata = {**row.launch_metadata, "concurrent": True}
        return update(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(runs, "_update_active_participant", after_read)
        patch.setattr(runs, "_now", lambda: expired)
        response = client.post("/v1/assessment-launch", json={"token": pair.token}, headers={"x-aiw-org-slug": "acme"})
        assert response.status_code == 410, response.text
    with SessionLocal() as db:
        row = db.get(Participant, pair.participant)
        if not renew:
            assert row.launch_metadata["concurrent"] and row.launch_metadata["expired_at"]
            return
        assert row.launch_metadata.get("employee_reset_pending") is True
        assert "expired_at" not in row.launch_metadata
        assert row.launch_expires_at == datetime.fromisoformat(changes[0]["expires_at"])
    assert sweep() == 0
    assert launch(client, pair, 200) == session


def test_expired_click_after_start_leaves_participant_unchanged(client, pair, monkeypatch):
    tab = open_link(client, pair)
    start_and_skip_tour(client, tab)
    # The link expires between the employee access check and the launch.
    expired = datetime.now(timezone.utc) + timedelta(days=15)
    for module in (runs, assessment_runs_records):
        monkeypatch.setattr(module, "_now", lambda: expired)
    before = database_rows()["assessment_participants"]
    open_link(client, pair, 410)
    assert database_rows()["assessment_participants"] == before


def test_changed_secret_cannot_reset_closed_link(client, operator_headers, pair, monkeypatch):
    close_unstarted(client, pair)
    settings = get_settings()
    monkeypatch.setattr(settings, "assessment_token_secret", "b" * 64 if settings.assessment_token_secret != "b" * 64 else "c" * 64)
    before = database_rows()
    for dry_run in (True, False):
        response = client.post(pair.path, headers=operator_headers, json={**WRITE, "dry_run": dry_run})
        assert response.status_code == 409, response.text
        assert response.json()["error_code"] == "employee_link_mismatch"
        assert database_rows() == before


def test_reset_repairs_legacy_closure_before_reopening(client, operator_headers, pair, monkeypatch):
    session = launch(client, pair)
    age_launch(pair)
    interrupt_autorevoke(monkeypatch, pair.participant, legacy=True)
    with SessionLocal.begin() as db:
        db.get(Participant, pair.participant).launch_token_hash = "a" * 64
    before = database_rows()
    check = client.post(pair.path, headers=operator_headers, json={**WRITE, "dry_run": True})
    assert check.status_code == 200 and database_rows() == before
    reset(client, operator_headers, pair)
    assert sweep() == 0
    with SessionLocal() as db:
        audits = db.scalars(select(AuditLogModel).where(
            AuditLogModel.resource_id == pair.participant,
            AuditLogModel.action.in_(["revoke", "employee_task_reset"]),
        ).order_by(AuditLogModel.created_at))
        assert [(r.action, r.actor_role) for r in audits] == [("revoke", "system"), ("employee_task_reset", "operator")]
    assert launch(client, pair, 200) == session
