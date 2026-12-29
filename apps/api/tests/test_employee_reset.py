from contextlib import contextmanager
import csv
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
import logging
from types import SimpleNamespace
from uuid import UUID, uuid4
from zipfile import ZipFile

import pytest
from sqlalchemy import event, select

from app.core.principal_context import PrincipalContext, with_principal
from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel as Participant, AssessmentRunModel, EmployeeLinkModel
from app.models.events import AuditLogModel, EventLogModel, PlatformOperatorAuditLogModel
from app.models.sessions import SessionModel
from app.repositories.runtime import session_repository
from app.repositories.session_clock import timebox_fields, timebox_started
from app.services import assessment_runs
from app.services.assessment_autorevoke import sweep_expired_assessment_participants
from app.services.assessment_runs_access import assessment_journey_expired
from app.services.assessment_runs_records import _participant_payload_from_row
from app.services.research_exports import build_raw_research_export
from assessment_run_helpers import freeze_run_time, interrupt_autorevoke
from employee_reset_fixture import invite_pair
from retired_rows import freeze_retired_protocol
from test_ws23_organizations import create_org
from test_ws23_shared_tier import database_rows
from test_ws23_staff_auth import add_staff, bearer, complete

EMAIL = "private@acme.example"
ADMIN = "/v1/org-portal/employee-reset"
WRITE = {"email": EMAIL, "dry_run": False}


@pytest.fixture
def pair(client, operator_headers):
    org = create_org(client, operator_headers)
    batch = invite_pair(client, operator_headers, org)
    tenant = org["organization_id"]
    prefix = f"/v1/operator/organizations/{tenant}"
    download = f"{prefix}/employee-uploads/{batch['id']}/links.csv"
    links = client.get(download, headers=operator_headers)
    assert links.status_code == 200, links.text
    token = next(csv.DictReader(StringIO(links.text)))["link"].rsplit("/", 1)[1]
    with SessionLocal() as db:
        employee = db.scalar(select(EmployeeLinkModel).filter_by(tenant_id=tenant, email=EMAIL))
        return SimpleNamespace(org=org, tenant=tenant, run=batch["run_id"], participant=employee.participant_id,
                               path=prefix + "/employee-reset", download=download, links=links.content, token=token)


def open_link(client, pair, expected=201):
    response = client.post("/v1/assessment-launch", json={"token": pair.token}, headers={"x-aiw-org-slug": "acme"})
    assert response.status_code == expected, response.text
    return response.json()


def launch(client, pair, expected=201):
    return open_link(client, pair, expected)["session_id"]


def accept_start(client, tab):
    response = client.post(
        f"/v1/sessions/{tab['session_id']}/events",
        headers={"Authorization": f"Bearer {tab['access_token']}"},
        json={"events": [{"event_type": "candidate_preflight_acknowledged", "payload": {}},
                         {"event_type": "preflight_completed", "payload": {"source": "cowork_preflight"}}]},
    )
    assert response.status_code == 202, response.text


def identities():
    with SessionLocal() as db:
        return tuple(set(db.scalars(select(column))) for column in
                     (Participant.id, EmployeeLinkModel.participant_id, SessionModel.id))


def age_launch(pair):
    with SessionLocal.begin() as db:
        db.get(Participant, pair.participant).launched_at = datetime.now(timezone.utc) - timedelta(hours=25)


def close_unstarted(client, pair):
    session = launch(client, pair)
    age_launch(pair)
    assert sweep_expired_assessment_participants() == 1
    return session


@pytest.mark.parametrize("expired", [True, False], ids=["expired", "valid"])
def test_reset_same_invitation_and_fixed_expiry(client, operator_headers, pair, monkeypatch, expired):
    now = datetime.now(timezone.utc) + timedelta(minutes=1)
    freeze_run_time(monkeypatch, lambda: now)
    with SessionLocal.begin() as db:
        if expired:
            db.get(Participant, pair.participant).launch_expires_at = now - timedelta(days=1)
        other = db.scalar(select(Participant).where(Participant.id != pair.participant))
        untouched = other.launch_expires_at
    if expired:
        assert client.post("/v1/employee-links/inspect", headers={"x-aiw-org-slug": "acme"},
                           json={"token": pair.token}).status_code == 404
    ids = identities()
    before = database_rows()
    body = {"email": "  PRIVATE@Acme.example ", "reason": "link_expired", "dry_run": True}
    check = client.post(pair.path, headers=operator_headers, json=body)
    assert check.status_code == 200, check.text
    assert database_rows() == before
    response = client.post(pair.path, headers=operator_headers, json={**body, "dry_run": False})
    assert response.status_code == 200, response.text
    assert check.json() == {**response.json(), "dry_run": True}
    assert response.json()["dry_run"] is False
    assert datetime.fromisoformat(response.json()["expires_at"]) == now + timedelta(days=14)
    assert identities() == ids
    with SessionLocal() as db:
        assert db.scalar(select(Participant).where(Participant.id != pair.participant)).launch_expires_at == untouched
        assert db.get(Participant, pair.participant).launch_expires_at.replace(tzinfo=timezone.utc) == now + timedelta(days=14)
    assert client.get(pair.download, headers=operator_headers).content == pair.links
    launch(client, pair)


def test_autorevoked_restores_batch_and_session_until_next_open(client, operator_headers, pair, monkeypatch):
    session = close_unstarted(client, pair)
    assert client.get(pair.download, headers=operator_headers).status_code == 409
    ids = identities()
    before = database_rows()
    check = client.post(pair.path, headers=operator_headers, json={**WRITE, "dry_run": True})
    assert check.status_code == 200, check.text
    assert database_rows() == before
    reset = client.post(pair.path, headers=operator_headers, json=WRITE)
    assert reset.status_code == 200, reset.text
    assert identities() == ids
    restored = client.get(pair.download, headers=operator_headers)
    assert restored.status_code == 200 and restored.content == pair.links
    later = datetime.fromisoformat(reset.json()["expires_at"]) - timedelta(hours=1)
    freeze_run_time(monkeypatch, lambda: later)
    assert sweep_expired_assessment_participants() == 0
    assert launch(client, pair, 200) == session
    with SessionLocal() as db:
        assert db.get(Participant, pair.participant).launched_at.replace(tzinfo=timezone.utc) == later
    assert identities() == ids


def test_reset_restores_dashboard_and_keeps_one_export_row(client, operator_headers, pair):
    session = close_unstarted(client, pair)
    admin = bearer(complete(client, add_staff(client, operator_headers, pair.org)))
    for invited in (1, 2):
        dashboard = client.get("/v1/org-portal/dashboard", headers=admin)
        assert dashboard.status_code == 200, dashboard.text
        assert dashboard.json()["totals"]["invited"] == invited
        with (
            with_principal(PrincipalContext(tenant_id=pair.tenant, user_id="fixture", actor_type="staff")),
            build_raw_research_export(run_id=UUID(pair.run), tenant_id=pair.tenant) as body,
            ZipFile(body) as archive,
        ):
            rows = [json.loads(line) for line in archive.read("records/participants.jsonl").splitlines()]
            assert [(p["id"], p["session_id"]) for p in rows if p["participant_email"] == EMAIL] == [(pair.participant, session)]
        if invited == 1:
            assert client.post(ADMIN, headers=admin, json=WRITE).status_code == 200


@pytest.mark.parametrize("state", [
    "in_progress", "submitted", "time_ran_out", "scored", "tour_cap", "submitted_at", "scored_at", "score_job_id",
])
def test_started_task_never_changes(client, operator_headers, pair, state):
    session = launch(client, pair)
    if state in {"in_progress", "time_ran_out", "tour_cap"}:
        start = datetime.now(timezone.utc) - (timedelta() if state == "in_progress" else timedelta(days=1))
        events = [{"event_type": "session_started", "occurred_at": start, "payload": {"source": "preflight_accepted"}}]
        if state == "tour_cap":
            events.append({"event_type": "session_timebox_tour_deferred", "occurred_at": start, "payload": {}})
        with with_principal(PrincipalContext(tenant_id=pair.tenant, user_id="fixture", actor_type="staff")):
            session_repository.append_events(UUID(session), events, producer="session_lifecycle")
            if state == "time_ran_out":
                assert timebox_fields(session_repository.get_session(UUID(session)))["timebox_state"] == "expired"
    if state in {"in_progress", "submitted", "scored"}:
        with SessionLocal.begin() as db:
            db.get(SessionModel, session).status = state
    elif state in {"submitted_at", "scored_at", "score_job_id"}:
        with SessionLocal.begin() as db:
            value = str(uuid4()) if state == "score_job_id" else datetime.now(timezone.utc)
            setattr(db.get(Participant, pair.participant), state, value)
    assert_started_refusal(client, operator_headers, pair)


def assert_started_refusal(client, operator_headers, pair):
    before = database_rows()
    for dry_run in (True, False):
        response = client.post(pair.path, headers=operator_headers, json={**WRITE, "dry_run": dry_run})
        assert response.status_code == 409, response.text
        assert response.json()["error_code"] == "employee_task_started"
        assert database_rows() == before


def test_reset_refused_during_deferred_tour(client, operator_headers, pair):
    tab = open_link(client, pair)
    accept_start(client, tab)
    session = UUID(tab["session_id"])
    with with_principal(PrincipalContext(tenant_id=pair.tenant, user_id="fixture", actor_type="staff")):
        events = session_repository.list_events(session)
        assert any(e["event_type"] == "session_timebox_tour_deferred" for e in events)
        assert not timebox_started(session_repository.get_session(session), events=events)
    assert_started_refusal(client, operator_headers, pair)


def test_open_tab_start_after_reset_sets_journey_limit(client, operator_headers, pair):
    tab = open_link(client, pair)
    assert client.post(pair.path, headers=operator_headers, json=WRITE).status_code == 200
    accept_start(client, tab)
    with SessionLocal() as db:
        started = db.scalars(select(EventLogModel.occurred_at).filter_by(
            session_id=tab["session_id"], event_type="session_started",
        )).one()
        row = db.get(Participant, pair.participant)
        assert row.launched_at == started
        assert "employee_reset_pending" not in row.launch_metadata
        payload = _participant_payload_from_row(row)
    deadline = started + timedelta(hours=24)
    assert not assessment_journey_expired(payload, now=deadline - timedelta(seconds=1))
    assert assessment_journey_expired(payload, now=deadline)


def test_failed_start_preserves_pending_reset(client, operator_headers, pair):
    tab = open_link(client, pair)
    assert client.post(pair.path, headers=operator_headers, json=WRITE).status_code == 200
    before = database_rows()
    with failed_insert(EventLogModel):
        accept_start(client, tab)
    assert database_rows() == before


def test_start_after_relaunch_keeps_first_return_time(client, operator_headers, pair):
    session = launch(client, pair)
    assert client.post(pair.path, headers=operator_headers, json=WRITE).status_code == 200
    tab = open_link(client, pair, 200)
    assert tab["session_id"] == session
    with SessionLocal() as db:
        first_return = db.get(Participant, pair.participant).launched_at
        assert first_return is not None
    accept_start(client, tab)
    with SessionLocal() as db:
        assert db.get(Participant, pair.participant).launched_at == first_return


def test_link_after_open_tab_start_preserves_task(client, operator_headers, pair, monkeypatch):
    tab = open_link(client, pair)
    assert client.post(pair.path, headers=operator_headers, json=WRITE).status_code == 200
    accept_start(client, tab)
    ended = client.post(
        f"/v1/sessions/{tab['session_id']}/events", headers={"Authorization": f"Bearer {tab['access_token']}"},
        json={"events": [{"event_type": "cowork_tour_terminated", "payload": {"reason": "skipped"}}]},
    )
    assert ended.status_code == 202, ended.text
    now = datetime.now(timezone.utc)
    freeze_run_time(monkeypatch, lambda: now)
    for submitted in (False, True):
        if submitted:
            with SessionLocal.begin() as db:
                db.get(SessionModel, tab["session_id"]).status = "submitted"
                db.get(Participant, pair.participant).submitted_at = now
            now += timedelta(days=5)
        before = database_rows()
        assert launch(client, pair, 200) == tab["session_id"]
        # The launch route still audits access. The task and its history stay unchanged.
        after = database_rows()
        for table in ("assessment_participants", "sessions", "event_logs"):
            assert after[table] == before[table]


def test_reset_between_closure_and_reconciliation(client, operator_headers, pair, monkeypatch):
    reconcile = assessment_runs._reconcile_revoked_participant_projection

    def reset_then_reconcile(*args, **kwargs):
        reset = client.post(pair.path, headers=operator_headers, json=WRITE)
        assert reset.status_code == 200, reset.text
        payload, changed = reconcile(*args, **kwargs)
        assert not changed and payload["revoked_at"] is None
        return payload, changed

    monkeypatch.setattr(assessment_runs, "_reconcile_revoked_participant_projection", reset_then_reconcile)
    session = close_unstarted(client, pair)
    assert sweep_expired_assessment_participants() == 0
    with SessionLocal() as db:
        actions = db.scalars(select(AuditLogModel.action).where(
            AuditLogModel.resource_id == pair.participant,
            AuditLogModel.action.in_(["revoke", "employee_task_reset"]),
        ).order_by(AuditLogModel.created_at))
        assert list(actions) == ["revoke", "employee_task_reset"]
        db.scalars(select(EventLogModel).filter_by(session_id=session, event_type="session_voided")).one()
        assert db.get(SessionModel, session).status == "active"
    assert launch(client, pair, 200) == session


@pytest.mark.parametrize("interrupted", [False, True])
def test_each_automatic_closure_has_one_audit_and_void(client, operator_headers, pair, monkeypatch, interrupted):
    session = close_unstarted(client, pair)
    assert client.post(pair.path, headers=operator_headers, json=WRITE).status_code == 200
    assert launch(client, pair, 200) == session
    age_launch(pair)
    if interrupted:
        interrupt_autorevoke(monkeypatch, pair.participant, legacy=True)
    assert sweep_expired_assessment_participants() == 1
    assert sweep_expired_assessment_participants() == 0
    with SessionLocal() as db:
        revoked = db.get(Participant, pair.participant).revoked_at
        for stamps in (
            db.scalars(select(AuditLogModel.created_at).filter_by(action="revoke", resource_id=pair.participant)),
            db.scalars(select(EventLogModel.created_at).filter_by(event_type="session_voided", session_id=session)),
        ):
            first, second = sorted(stamps)
            assert first < revoked <= second


def test_open_unstarted_session_resets_once_per_return(client, operator_headers, pair, monkeypatch):
    session = launch(client, pair)
    now = datetime.now(timezone.utc) + timedelta(hours=1)
    freeze_run_time(monkeypatch, lambda: now)
    assert client.post(pair.path, headers=operator_headers, json={**WRITE, "reason": "could_not_start"}).status_code == 200
    assert launch(client, pair, 200) == session
    now += timedelta(hours=23)
    assert launch(client, pair, 200) == session
    assert sweep_expired_assessment_participants() == 0
    now += timedelta(hours=1)
    assert sweep_expired_assessment_participants() == 1


def test_retired_session_refuses_before_reset(client, operator_headers, pair):
    session = launch(client, pair)
    freeze_retired_protocol(UUID(session), protocol="legacy", tenant_id=pair.tenant)
    before = database_rows()
    response = client.post(pair.path, headers=operator_headers, json=WRITE)
    assert response.status_code == 409 and response.json()["error_code"] == "scoring_protocol_retired"
    assert database_rows() == before


def test_admin_scope_and_non_admin_denial(client, operator_headers, pair):
    other = create_org(client, operator_headers, slug="another")
    foreign = bearer(complete(client, add_staff(client, operator_headers, other), "another"), "another")
    staff = bearer(complete(client, add_staff(client, operator_headers, pair.org, role="org_staff")))
    before = database_rows()
    for email in (EMAIL, "missing@acme.example"):
        response = client.post(ADMIN, headers=foreign, json={**WRITE, "email": email})
        assert response.status_code == 404, response.text
        assert response.json()["error_code"] == "employee_task_not_found"
    assert client.post(ADMIN, headers=foreign, json={**WRITE, "organization_id": pair.tenant}).status_code == 422
    assert client.post(ADMIN, headers=staff, json=WRITE).status_code == 403
    assert client.post(pair.path, headers=foreign, json=WRITE).status_code == 403
    assert database_rows() == before


def test_repeat_reset_audits_both_principals_without_employee_email(client, operator_headers, pair, caplog):
    auth = complete(client, add_staff(client, operator_headers, pair.org))
    admin = bearer(auth)
    caplog.clear()
    caplog.set_level(logging.INFO)
    before = database_rows()
    bad = client.post(ADMIN, headers=admin, json={**WRITE, "reason": "free text"})
    assert bad.status_code == 422 and bad.json()["error_code"] == "validation_error"
    assert database_rows() == before
    now = datetime.now(timezone.utc)
    assert client.post(ADMIN, headers=admin, json=WRITE).status_code == 200
    assert client.post(pair.path, headers=operator_headers, json={**WRITE, "reason": "other"}).status_code == 200
    refused = client.post(pair.path, headers=operator_headers, json={**WRITE, "email": "absent@acme.example"})
    assert refused.status_code == 404
    assert "employee-reset" in caplog.text
    assert EMAIL not in caplog.text and "absent@acme.example" not in caplog.text
    with SessionLocal() as db:
        records = list(db.scalars(select(AuditLogModel).filter_by(action="employee_task_reset").order_by(AuditLogModel.created_at)))
        assert [(r.actor_role, r.metadata_json) for r in records] == [
            ("org_admin", {"actor_id": auth.json()["session"]["user_id"]}),
            ("operator", {"actor_id": "operator@cornell.edu", "reason": "other"}),
        ]
        for record in records:
            assert record.tenant_id == pair.tenant and record.created_at >= now
            assert record.resource_type == "assessment_participant" and record.resource_id == pair.participant
        operator = db.scalars(select(PlatformOperatorAuditLogModel).filter_by(action="employee_task_reset")).one()
        assert operator.actor_subject == "operator@cornell.edu"
        assert operator.outcome == "success" and operator.target_tenant_id == pair.tenant
        assert EMAIL not in str(vars(operator))


@pytest.mark.parametrize("state,code", [
    ("task2", "employee_task_not_found"), ("manual", "employee_task_unavailable"),
    ("mismatch", "employee_link_mismatch"), ("closed", "assessment_run_closed"),
])
def test_reset_preserves_other_blocks(client, operator_headers, pair, state, code):
    with SessionLocal.begin() as db:
        participant = db.get(Participant, pair.participant)
        if state == "task2":
            participant.attempt_index = 2
        elif state == "manual":
            participant.revoked_at = datetime.now(timezone.utc)
            participant.revoked_by_user_id = "admin"
        elif state == "mismatch":
            participant.launch_token_hash = "0" * 64
        else:
            db.get(AssessmentRunModel, pair.run).status = "closed"
    before = database_rows()
    response = client.post(pair.path, headers=operator_headers, json=WRITE)
    assert response.status_code == (404 if state == "task2" else 409), response.text
    assert response.json()["error_code"] == code
    assert database_rows() == before


@contextmanager
def failed_insert(model):
    def fail(*args, **kwargs):
        raise RuntimeError("insert failed")

    event.listen(model, "after_insert", fail)
    try:
        with pytest.raises(RuntimeError, match="insert failed"):
            yield
    finally:
        event.remove(model, "after_insert", fail)


@pytest.mark.parametrize("ledger", ["tenant", "operator"])
def test_audit_failure_rolls_back_reopening(client, operator_headers, pair, ledger):
    close_unstarted(client, pair)
    before = database_rows()
    with failed_insert(AuditLogModel if ledger == "tenant" else PlatformOperatorAuditLogModel):
        client.post(pair.path, headers=operator_headers, json=WRITE)
    assert database_rows() == before
