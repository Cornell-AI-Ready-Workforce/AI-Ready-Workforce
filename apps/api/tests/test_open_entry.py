"""Open entry creates a resumable participant using server-owned run config."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.services import assessment_launch_tokens
from app.services import (
    assessment_runs_attempts as run_attempts,
    assessment_runs_lifecycle as run_lifecycle,
    assessment_runs_entry as run_entry,
)
from app.core import (
    assessment_runs_common as run_common,
)
from app.repositories.store import store
from test_study_entry import _create_run
from assessment_run_helpers import freeze_run_time
from session_fixture_writes import save_session_in_status


VISITOR_ID = "7f3b9921-179a-4b38-ab38-8bba067d7e4f"
ENTRY = "/v1/assessment-open-entry"


def test_revoked_open_visitor_can_start_again(client, admin_headers, open_entry_configured):
    assert client.post(ENTRY, json={"visitor_id": VISITOR_ID}).status_code == 201
    participant = next(iter(store.assessment_participants.values()))
    revoked = client.post(
        f"/v1/assessment-runs/{open_entry_configured}/participants/{participant['id']}/revoke",
        headers=admin_headers, json={"reason": "autorevoke_24h"},
    )
    assert revoked.status_code == 200
    again = client.post(ENTRY, json={"visitor_id": VISITOR_ID})
    assert again.status_code == 201, again.text
    assert len(list(store.assessment_participants.values())) == 2


@pytest.fixture()
def open_entry_configured(client, admin_headers, monkeypatch) -> str:
    run_id = _create_run(client, admin_headers, panel_study=False, policy={"improvement_bonus": False})
    settings = get_settings()
    monkeypatch.setattr(settings, "open_entry_org_slug", "tenant-a")
    from app.db.session import SessionLocal
    from app.models.organizations import OrganizationModel
    with SessionLocal.begin() as db:
        org = db.get(OrganizationModel, "tenant_a")
        org.slug, org.open_entry_run_id = "tenant-a", run_id
    return run_id


def test_open_entry_mints_launch_and_stores_visitor(client, open_entry_configured):
    entered = client.post(ENTRY, json={"visitor_id": VISITOR_ID})
    assert entered.status_code == 201, entered.text
    assert entered.json()["start_url"].startswith("/assessment/start?token=")
    token = entered.json()["start_url"].split("token=", 1)[1]
    rows = [row for row in store.assessment_participants.values() if row.get("run_id") == open_entry_configured]
    assert len(rows) == 1
    row = rows[0]
    assert row["organization_id"] == "tenant_a"
    assert row["launch_metadata"]["external_ref"] == {"visitor_id": VISITOR_ID}
    alias = assessment_launch_tokens.hash_assessment_launch_token(f"open-entry-alias:{token}")[:12]
    assert row["participant_label"] == f"Open visitor {alias}"
    assert row["participant_email"] == f"open-{alias}@example.invalid"
    assert VISITOR_ID not in row["participant_label"]
    assert VISITOR_ID not in row["participant_email"]
    launched = client.post("/v1/assessment-launch", json={"token": token})
    assert launched.status_code == 201, launched.text
    assert launched.json()["organization_id"] == "tenant_a"


def test_open_entry_resumes_same_visitor(client, open_entry_configured):
    first = client.post(ENTRY, json={"visitor_id": VISITOR_ID})
    again = client.post(ENTRY, json={"visitor_id": VISITOR_ID})
    assert first.status_code == 201, first.text
    assert again.status_code == 200, again.text
    assert again.json() == first.json()
    assert len(list(store.assessment_participants.values())) == 1


def test_open_entry_view_and_start_have_distinct_operator_counts(client, operator_headers, open_entry_configured, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from app.repositories import session_clock
    from app.repositories.runtime import session_repository
    from retired_rows import freeze_retired_protocol

    operator = "/v1/operator/organizations/tenant_a"
    family_id = UUID(store.assessment_runs[UUID(open_entry_configured)]["task_family_id"])
    family = store.task_families[family_id]
    family["governance_policy"]["duration_minutes"] = 20
    store.task_families[family_id] = family

    def counts():
        response = client.get(operator, headers=operator_headers)
        assert response.status_code == 200, response.text
        org = response.json()
        return org["entered_count"], org["completed_count"], org["usage"]["sessions"]

    before = counts()
    view = client.get(ENTRY)
    assert view.status_code == 200, view.text
    assert view.json() == {"mode": "begin", "time_limit_minutes": 20, "second_task": False,
                           "version": view.json()["version"], "resume_key": None, "resume_surface": None}
    assert not list(store.assessment_participants.values())
    assert counts() == before == (0, 0, 0)

    family["governance_policy"]["duration_minutes"] = 25
    store.task_families[family_id] = family
    stale = client.post(ENTRY, json={"visitor_id": VISITOR_ID, "view_version": view.json()["version"]})
    assert stale.status_code == 409
    assert stale.json()["detail"] == "open_entry_view_changed"
    assert not list(store.assessment_participants.values())
    refreshed = client.get(ENTRY)
    assert refreshed.json()["time_limit_minutes"] == 25
    view = refreshed

    started = client.post(ENTRY, json={"visitor_id": VISITOR_ID, "view_version": view.json()["version"]})
    assert started.status_code == 201, started.text
    token = started.json()["start_url"].split("token=", 1)[1]
    launch = client.post("/v1/assessment-launch", json={"token": token})
    assert launch.status_code == 201, launch.text
    assert counts() == (0, 0, 1)

    access = {"Authorization": f"Bearer {launch.json()['access_token']}"}
    session = launch.json()["session_id"]
    preflight = client.post(f"/v1/sessions/{session}/events", headers=access, json={"events": [
        {"event_type": "candidate_preflight_acknowledged", "payload": {
            "acknowledged_items": ["task_expectations", "ai_policy", "feedback_visibility"],
            "surface": "cowork_workspace",
        }},
        {"event_type": "preflight_completed", "payload": {"source": "entry_launch"}},
    ]})
    assert preflight.status_code == 202, preflight.text
    assert counts() == (1, 0, 1)
    existing = client.get(ENTRY, headers={"x-aiw-open-visitor": VISITOR_ID})
    assert existing.json()["mode"] == "begin"
    assert existing.json()["resume_surface"] == "launch"
    assert counts() == (1, 0, 1)

    # Seeded selections and inherited bootstrap events are not candidate work.
    seed = next(event for event in session_repository.list_events(UUID(session))
                if event["event_type"] == "workspace_deliverable_selection_changed")
    assert seed["payload"]["actor_type"] == "system"
    session_repository.append_events(UUID(session), [{
        "event_type": "session_started", "payload": {"source": "attempt_1_inheritance"},
    }], producer="session_lifecycle")
    assert any(event["payload"].get("source") == "attempt_1_inheritance"
               for event in session_repository.list_events(UUID(session)))
    assert client.get(ENTRY, headers={"x-aiw-open-visitor": VISITOR_ID}).json()["mode"] == "begin"

    session_repository.append_events(UUID(session), [{
        "event_type": seed["event_type"], "payload": {**seed["payload"], "actor_type": "candidate"},
    }], producer="candidate_workspace")
    assert client.get(ENTRY, headers={"x-aiw-open-visitor": VISITOR_ID}).json()["mode"] == "continue"

    future = datetime.now(timezone.utc) + timedelta(hours=1)
    monkeypatch.setattr(session_clock, "_now", lambda: future)
    due = client.get(ENTRY, headers={"x-aiw-open-visitor": VISITOR_ID})
    assert due.json()["mode"] == "continue"
    assert due.json()["resume_key"] is None
    assert session_repository.get_session(UUID(session)).status == "active"
    assert counts() == (1, 0, 1)

    monkeypatch.setattr(session_clock, "_now", lambda: future - timedelta(hours=1))
    participant_id = UUID(launch.json()["participant_id"])
    participant = store.assessment_participants[participant_id]
    store.assessment_participants[participant_id] = {
        **participant, "launch_expires_at": (future - timedelta(days=1)).isoformat(),
    }
    expired_link = client.get(ENTRY, headers={"x-aiw-open-visitor": VISITOR_ID})
    assert expired_link.status_code == 410
    assert not store.assessment_participants[participant_id]["revoked_at"]
    store.assessment_participants[participant_id] = participant

    freeze_retired_protocol(UUID(session), protocol="moves_v1")
    retired = client.get(ENTRY, headers={"x-aiw-open-visitor": VISITOR_ID})
    assert retired.json()["resume_key"] is None
    refusal = client.post("/v1/assessment-launch", json={"token": token})
    assert refusal.status_code == 409
    assert refusal.json()["error_code"] == "scoring_protocol_retired"


@pytest.mark.parametrize(
    "external_ref",
    [{"visitor_id": str(uuid4())}, {"visitor_id": VISITOR_ID, "extra": "value"}],
)
def test_open_entry_rejects_mismatched_external_ref(client, open_entry_configured, external_ref):
    assert client.post(ENTRY, json={"visitor_id": VISITOR_ID}).status_code == 201
    key, row = next(iter(store.assessment_participants.items()))
    row["launch_metadata"]["external_ref"] = external_ref
    store.assessment_participants[key] = row
    response = client.post(ENTRY, json={"visitor_id": VISITOR_ID})
    assert response.status_code == 404, response.text
    assert "start_url" not in response.json()


@pytest.mark.parametrize(
    "payload",
    [
        {"visitor_id": VISITOR_ID.upper()},
        {"visitor_id": "not-a-uuid"},
        {"visitor_id": VISITOR_ID, "tenant_id": "tenant_b"},
    ],
)
def test_open_entry_rejects_invalid_request(client, payload):
    assert client.post(ENTRY, json=payload).status_code == 422


def test_open_entry_unconfigured_fails_closed(client, open_entry_configured, monkeypatch):
    monkeypatch.setattr(get_settings(), "open_entry_org_slug", None)
    response = client.post(ENTRY, json={"visitor_id": VISITOR_ID})
    assert response.status_code == 503, response.text
    assert "AIW_OPEN_ENTRY_ORG_SLUG" in response.json()["detail"]


def test_open_entry_closed_run_conflicts(client, admin_headers, open_entry_configured):
    closed = client.patch(
        f"/v1/assessment-runs/{open_entry_configured}",
        headers=admin_headers,
        json={"status": "closed"},
    )
    assert closed.status_code == 200, closed.text
    assert client.post(ENTRY, json={"visitor_id": VISITOR_ID}).status_code == 409


def test_open_entry_unknown_run(client, open_entry_configured, monkeypatch):
    monkeypatch.setattr(get_settings(), "open_entry_org_slug", "missing-org")
    assert client.post(ENTRY, json={"visitor_id": VISITOR_ID}).status_code == 503


def test_open_entry_token_domain_separation():
    run_id = uuid4()
    open_token = assessment_launch_tokens.derive_open_entry_launch_token(run_id=run_id, visitor_id=VISITOR_ID)
    study_token = assessment_launch_tokens.derive_study_entry_launch_token(
        run_id=run_id, connect_participant_id=VISITOR_ID
    )
    assert open_token != study_token
    assert open_token == assessment_launch_tokens.derive_open_entry_launch_token(
        run_id=UUID(str(run_id)), visitor_id=VISITOR_ID
    )


def test_open_entry_concurrent_first_arrivals_resume_after_conflict(client, open_entry_configured, monkeypatch):
    real_create = run_lifecycle.create_assessment_participant
    calls = {"n": 0}

    def racing_create(**kwargs):
        result = real_create(**kwargs)
        if calls["n"] == 0:
            calls["n"] += 1
            raise IntegrityError("insert", {}, Exception("duplicate key"))
        return result

    monkeypatch.setattr(run_entry, "create_assessment_participant", racing_create)
    response = client.post(ENTRY, json={"visitor_id": VISITOR_ID})
    assert response.status_code == 200, response.text
    again = client.post(ENTRY, json={"visitor_id": VISITOR_ID})
    assert again.json() == response.json()
    assert len(list(store.assessment_participants.values())) == 1


def test_open_entry_rate_limit(client, open_entry_configured, monkeypatch):
    monkeypatch.setattr(get_settings(), "assessment_public_rate_limit", 1)
    assert client.post(ENTRY, json={"visitor_id": VISITOR_ID}).status_code == 201
    assert client.post(ENTRY, json={"visitor_id": VISITOR_ID}).status_code == 429


def test_expired_open_entry_restarts_before_sweep(client, open_entry_configured, monkeypatch):
    from datetime import timedelta
    from app.repositories.runtime import session_repository

    first = client.post(ENTRY, json={"visitor_id": VISITOR_ID})
    assert first.status_code == 201, first.text
    token = first.json()["start_url"].split("token=", 1)[1]
    launched = client.post("/v1/assessment-launch", json={"token": token})
    assert launched.status_code == 201, launched.text
    original_id = next(iter(store.assessment_participants))
    started = run_common._parse_datetime(store.assessment_participants[original_id]["launched_at"])
    freeze_run_time(monkeypatch, lambda: started + timedelta(hours=24))
    again = client.post(ENTRY, json={"visitor_id": VISITOR_ID})
    assert again.status_code == 201, again.text
    relaunched = client.post("/v1/assessment-launch", json={"token": again.json()["start_url"].split("token=", 1)[1]})
    assert relaunched.status_code == 201, relaunched.text
    assert relaunched.json()["session_id"] != launched.json()["session_id"]
    assert len(list(store.assessment_participants.values())) == 2
    original = store.assessment_participants[original_id]
    assert original["revoked_by_user_id"] == "system:assessment_autorevoke"
    assert original["revoke_reason"] == "autorevoke_24h"
    assert session_repository.get_session(UUID(launched.json()["session_id"])).status == "void"


def test_open_entry_restarts_expired_task2_and_keeps_finished_task1(client, admin_headers, monkeypatch):
    from datetime import timedelta
    from helpers import create_two_attempt_candidate_workspace_family
    from app.repositories.runtime import session_repository

    family = create_two_attempt_candidate_workspace_family()
    response = client.post("/v1/assessment-runs", headers=admin_headers, json={
        "title": "Open two-attempt run", "task_family_id": str(family.id),
        "policy": {"condition_assignment": "fixed", "feedback_condition": "ai_feedback"},
    })
    assert response.status_code == 201, response.text
    monkeypatch.setattr(get_settings(), "open_entry_org_slug", "tenant-a")
    from app.db.session import SessionLocal
    from app.models.organizations import OrganizationModel
    with SessionLocal.begin() as db:
        org = db.get(OrganizationModel, "tenant_a")
        org.slug, org.open_entry_run_id = "tenant-a", response.json()["id"]
    first = client.post(ENTRY, json={"visitor_id": VISITOR_ID})
    launched = client.post("/v1/assessment-launch", json={"token": first.json()["start_url"].split("token=", 1)[1]})
    assert launched.status_code == 201, launched.text
    session_id = UUID(launched.json()["session_id"])
    participant_id = UUID(launched.json()["participant_id"])
    session = session_repository.get_session(session_id)
    save_session_in_status(session.model_copy(update={"status": "scored"}))
    participant = store.assessment_participants[participant_id]
    assert run_attempts._ensure_next_assessment_attempt(participant, session_id=session_id, tenant_id="tenant_a")[0]
    future = run_common._parse_datetime(participant["launched_at"]) + timedelta(hours=24)
    freeze_run_time(monkeypatch, lambda: future)
    passive = client.get(ENTRY, headers={"x-aiw-open-visitor": VISITOR_ID})
    assert passive.status_code == 200, passive.text
    assert passive.json()["mode"] == "begin"
    assert not store.assessment_participants[participant_id]["revoked_at"]
    assert all(not row["revoked_at"] for row in store.assessment_participants.values())
    again = client.post(ENTRY, json={"visitor_id": VISITOR_ID})
    assert again.status_code == 201, again.text
    fresh = client.post("/v1/assessment-launch", json={"token": again.json()["start_url"].split("token=", 1)[1]})
    assert fresh.status_code == 201, fresh.text
    assert fresh.json()["session_id"] != str(session_id)
    assert not store.assessment_participants[participant_id]["revoked_at"]
    assert session_repository.get_session(session_id).status == "scored"
    second = next(row for row in store.assessment_participants.values() if row.get("source_session_id") == str(session_id))
    assert second["revoked_at"]
    assert second["revoked_by_user_id"] == "system:assessment_autorevoke"
