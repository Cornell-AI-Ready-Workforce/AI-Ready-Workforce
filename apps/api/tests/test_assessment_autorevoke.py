from datetime import timedelta
import importlib.util
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel
from app.models.events import AuditLogModel
from app.models.sessions import SessionModel
from app.services import (
    assessment_runs as runs,
    assessment_runs_access as access,
    assessment_runs_attempts as attempts,
)
from app.core import (
    assessment_runs_common as clock,
)
from app.repositories.runtime import session_repository
from app.repositories.store import store
from test_study_entry import (
    CONNECT_IDS,
    provisioned_second_attempt as _provisioned_second_attempt,
    active_second_attempt as _active_second_attempt,
)

from test_session_timebox import launched_workspace_session as _launched_workspace_session
from assessment_run_helpers import freeze_run_time
from session_fixture_writes import save_session_in_status

launched_workspace_session = _launched_workspace_session
provisioned_second_attempt = _provisioned_second_attempt
active_second_attempt = _active_second_attempt


def _age_journey(journey, monkeypatch, *, hours=24):
    with SessionLocal() as db:
        first = db.get(AssessmentParticipantModel, journey["first_participant_id"])
        started = clock._parse_datetime(first.launched_at)
    now = started + timedelta(hours=hours)
    freeze_run_time(monkeypatch, lambda: now)
    return now


def _status(session_id, status):
    session = session_repository.get_session(UUID(session_id))
    save_session_in_status(session.model_copy(update={"status": status}))


@pytest.mark.parametrize("first_status", ["in_progress", "submitted", "scored", "void"])
def test_sweep_preserves_finished_tasks_and_revokes_unlaunched_task2(
    client, provisioned_second_attempt, monkeypatch, first_status,
):
    from app.services.assessment_autorevoke import sweep_expired_assessment_participants

    journey = provisioned_second_attempt
    _status(journey["first_session_id"], first_status)
    _age_journey(journey, monkeypatch)
    first_id = UUID(journey["first_participant_id"])
    second_id = UUID(journey["second_participant_id"])
    before = dict(store.assessment_participants[first_id])
    expected = 2 if first_status in {"in_progress", "void"} else 1
    assert sweep_expired_assessment_participants() == expected
    first = store.assessment_participants[first_id]
    second = store.assessment_participants[second_id]
    assert second["revoked_at"]
    assert second["session_id"] is None
    assert second["revoke_reason"] == "autorevoke_24h"
    if first_status in {"in_progress", "void"}:
        assert first["revoked_at"]
        assert first["launch_token_hash"] != before["launch_token_hash"]
    else:
        assert first == before
        assert session_repository.get_session(UUID(journey["first_session_id"])).status == first_status
    assert sweep_expired_assessment_participants() == 0
    assert client.post("/v1/assessment-study-entry", json=CONNECT_IDS).status_code == 410
    assert len(list(store.assessment_participants.values())) == 2
    with SessionLocal() as db:
        audits = db.scalars(select(AuditLogModel).where(AuditLogModel.action == "revoke")).all()
        assert len(audits) == expected
        assert all(row.actor_role == "system" for row in audits)
        assert all(row.metadata_json["revoked_by_user_id"] == "system:assessment_autorevoke" for row in audits)


def test_active_task2_uses_task1_clock_and_shared_revoke_projection(
    client, active_second_attempt, monkeypatch,
):
    from app.services.assessment_autorevoke import sweep_expired_assessment_participants

    journey = active_second_attempt
    _status(journey["first_session_id"], "submitted")
    session_id = UUID(journey["second_session_id"])
    store.review_queue[session_id] = {
        "session_id": str(session_id), "tenant_id": "tenant_a", "status": "open",
        "reason": "needs_human_review", "created_by": "system",
        "created_at": clock._now().isoformat(), "updated_at": clock._now().isoformat(),
    }
    _age_journey(journey, monkeypatch)
    assert sweep_expired_assessment_participants() == 1
    assert session_repository.get_session(session_id).status == "void"
    events = [event for event in session_repository.list_events(session_id) if event["event_type"] == "session_voided"]
    assert len(events) == 1
    assert events[0]["actor"] == "system"
    assert events[0]["payload"] == {
        "reason": "autorevoke_24h",
        "participant_id": journey["second_participant_id"],
        "revoked_by_user_id": "system:assessment_autorevoke",
    }
    assert store.review_queue[session_id]["status"] == "voided"
    assert sweep_expired_assessment_participants() == 0
    assert len([event for event in session_repository.list_events(session_id) if event["event_type"] == "session_voided"]) == 1


@pytest.mark.parametrize("dry_run", [False, True])
def test_cli_continues_after_first_tenant_routing_failure(
    client, provisioned_second_attempt, monkeypatch, caplog, dry_run,
):
    from app.services import assessment_autorevoke
    from app.services.org_directory import ensure_organization

    _age_journey(provisioned_second_attempt, monkeypatch)
    tenant_id = "a_autorevoke_unroutable"
    ensure_organization(tenant_id, slug="autorevoke-unroutable")
    store.tenant_configs[tenant_id] = {**store.tenant_configs[tenant_id], "isolation_tier": "isolated_data"}
    assert assessment_autorevoke._organization_ids()[0] == tenant_id
    before = list(store.assessment_participants.values())
    monkeypatch.setattr(assessment_autorevoke.logger, "disabled", False)
    path = Path(__file__).parents[1] / "scripts/autorevoke_assessment_sessions.py"
    spec = importlib.util.spec_from_file_location("autorevoke_script", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr("sys.argv", [str(path)] + (["--dry-run"] if dry_run else []))

    with pytest.raises(assessment_autorevoke.AssessmentAutorevokeError, match="assessment_autorevoke_participant_failures:1"):
        module.main()

    if dry_run:
        assert list(store.assessment_participants.values()) == before
    else:
        assert all(row["revoked_at"] for row in store.assessment_participants.values())
    failures = [record for record in caplog.records if record.name == assessment_autorevoke.logger.name]
    assert [record.message for record in failures] == [
        f"assessment_autorevoke_tenant_failed tenant_id={tenant_id} error_class=TenantRoutingError",
    ]
    assert failures[0].exc_info is None


def test_sweep_under_deadline_and_cli_dry_run_write_nothing(
    client, provisioned_second_attempt, monkeypatch, capsys,
):
    from app.services.assessment_autorevoke import sweep_expired_assessment_participants

    journey = provisioned_second_attempt
    before = list(store.assessment_participants.values())
    _age_journey(journey, monkeypatch, hours=23.999)
    assert sweep_expired_assessment_participants() == 0
    _age_journey(journey, monkeypatch)
    response = client.post("/v1/assessment-launch", json={"token": journey["second_token"]})
    assert response.status_code == 410, response.text
    path = Path(__file__).parents[1] / "scripts/autorevoke_assessment_sessions.py"
    spec = importlib.util.spec_from_file_location("autorevoke_script", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr("sys.argv", [str(path), "--dry-run"])
    assert module.main() == 0
    assert "eligible=2" in capsys.readouterr().out
    assert list(store.assessment_participants.values()) == before
    with SessionLocal() as db:
        assert not db.scalars(select(AuditLogModel).where(AuditLogModel.action == "revoke")).all()


@pytest.mark.parametrize("task", ["first", "second"])
def test_expired_candidate_access_is_denied_before_sweep(
    client, active_second_attempt, monkeypatch, task,
):
    journey = active_second_attempt
    _age_journey(journey, monkeypatch)
    session_id = UUID(journey[f"{task}_session_id"])
    session = session_repository.get_session(session_id)
    from app.core.security import issue_access_token
    token = issue_access_token(role="candidate", user_id=session.candidate_id, tenant_id="tenant_a")
    response = client.get(f"/v1/sessions/{session_id}", headers={"Authorization": f"Bearer {token.access_token}"})
    assert response.status_code == 410, response.text
    assert response.json()["detail"] == "assessment participant access was revoked"
    for read in ("self-assessment", "self-reflection"):
        response = client.get(
            f"/v1/assessment-sessions/{session_id}/{read}",
            headers={"Authorization": f"Bearer {token.access_token}"},
        )
        assert response.status_code == 410, response.text
    mutation = client.post(
        f"/v1/sessions/{session_id}/events",
        headers={"Authorization": f"Bearer {token.access_token}"},
        json={"events": [{"event_type": "candidate_preflight_acknowledged", "payload": {}}]},
    )
    assert mutation.status_code == 410, mutation.text
    launched = client.post("/v1/assessment-launch", json={"token": journey["second_token" if task == "second" else "stable_token"]})
    assert launched.status_code == 410, launched.text
    assert client.post("/v1/assessment-study-entry", json=CONNECT_IDS).status_code == 410
    assert not store.assessment_participants[UUID(journey[f"{task}_participant_id"])]["revoked_at"]


@pytest.mark.parametrize("second_status", ["submitted", "scored"])
def test_completed_task2_is_untouched(client, active_second_attempt, monkeypatch, second_status):
    from app.services.assessment_autorevoke import sweep_expired_assessment_participants

    journey = active_second_attempt
    _status(journey["first_session_id"], "scored")
    _status(journey["second_session_id"], second_status)
    before = list(store.assessment_participants.values())
    _age_journey(journey, monkeypatch)
    assert sweep_expired_assessment_participants() == 0
    assert list(store.assessment_participants.values()) == before
    assert session_repository.get_session(UUID(journey["second_session_id"])).status == second_status


def test_unopened_task1_keeps_fourteen_day_link(client, admin_headers, monkeypatch):
    from app.services.assessment_autorevoke import sweep_expired_assessment_participants
    from test_assessment_run_lifecycle import _create_run, _add_participant, _token

    run = _create_run(client, admin_headers)
    participant = _add_participant(client, admin_headers, run["id"])
    before = store.assessment_participants[UUID(participant["id"])]
    now = clock._now() + timedelta(days=13)
    freeze_run_time(monkeypatch, lambda: now)
    assert sweep_expired_assessment_participants() == 0
    assert store.assessment_participants[UUID(participant["id"])] == before
    assert client.post("/v1/assessment-launch", json={"token": _token(participant)}).status_code == 201


@pytest.mark.parametrize("interrupted_status", ["active", "void"])
def test_sweep_recovers_interrupted_projection(client, active_second_attempt, monkeypatch, interrupted_status):
    from app.services.assessment_autorevoke import sweep_expired_assessment_participants

    journey = active_second_attempt
    _status(journey["first_session_id"], "submitted")
    _age_journey(journey, monkeypatch)
    real_projection = runs._ensure_revoked_session_projection

    def interrupted(*args, **kwargs):
        raise RuntimeError("projection_interrupted")

    monkeypatch.setattr(runs, "_ensure_revoked_session_projection", interrupted)
    with pytest.raises(RuntimeError, match="assessment_autorevoke_participant_failures:1"):
        sweep_expired_assessment_participants()
    second_id = UUID(journey["second_participant_id"])
    assert store.assessment_participants[second_id]["revoked_at"]
    with SessionLocal() as db:
        db.get(SessionModel, journey["second_session_id"]).status = interrupted_status
        db.commit()
    monkeypatch.setattr(runs, "_ensure_revoked_session_projection", real_projection)
    assert sweep_expired_assessment_participants() == 1
    assert sweep_expired_assessment_participants() == 0
    assert session_repository.get_session(UUID(journey["second_session_id"])).status == "void"



def test_submit_wins_between_expiry_check_and_void(client, active_second_attempt, monkeypatch):
    from app.services.assessment_autorevoke import sweep_expired_assessment_participants

    journey = active_second_attempt
    _status(journey["first_session_id"], "submitted")
    _age_journey(journey, monkeypatch)
    real_lock = runs.lock_participant_session_first
    raced = []

    # The submit commits after the expiry check and before the revoke takes the session row lock.
    def commit_submit_before_lock(db, *args, **kwargs):
        if not raced:
            raced.append(True)
            session = session_repository.get_session(UUID(journey["second_session_id"]))
            save_session_in_status(session.model_copy(update={"status": "submitted", "final_response": "submitted answer"}))
        return real_lock(db, *args, **kwargs)

    monkeypatch.setattr(runs, "lock_participant_session_first", commit_submit_before_lock)
    assert sweep_expired_assessment_participants() == 0
    assert raced == [True]
    session = session_repository.get_session(UUID(journey["second_session_id"]))
    assert session.status == "submitted"
    assert session.final_response == "submitted answer"
    assert not store.assessment_participants[UUID(journey["second_participant_id"])]["revoked_at"]
    assert not any(event["event_type"] == "session_voided" for event in session_repository.list_events(session.id))


def test_an_interrupted_autorevoke_commits_nothing_and_the_sweep_heals_an_older_half_state(
    client, active_second_attempt, monkeypatch,
):
    from app.services.assessment_autorevoke import sweep_expired_assessment_participants

    journey = active_second_attempt
    _status(journey["first_session_id"], "submitted")
    _age_journey(journey, monkeypatch)
    real_transition = runs.transition_session_status

    def interrupt_after_void(*args, **kwargs):
        real_transition(*args, **kwargs)
        raise RuntimeError("interrupted_after_void")

    monkeypatch.setattr(runs, "transition_session_status", interrupt_after_void)
    with pytest.raises(RuntimeError, match="assessment_autorevoke_participant_failures:1"):
        sweep_expired_assessment_participants()
    # The void and the participant revoke share one transaction: the interruption rolls back both.
    assert session_repository.get_session(UUID(journey["second_session_id"])).status == "active"
    assert not store.assessment_participants[UUID(journey["second_participant_id"])]["revoked_at"]
    monkeypatch.setattr(runs, "transition_session_status", real_transition)
    # An older build committed the void alone; the sweep still finishes the revoke.
    _status(journey["second_session_id"], "void")
    assert client.post("/v1/assessment-launch", json={"token": journey["second_token"]}).status_code == 410
    assert sweep_expired_assessment_participants() == 1
    assert store.assessment_participants[UUID(journey["second_participant_id"])]["revoked_at"]
    assert sweep_expired_assessment_participants() == 0


def test_staff_retry_keeps_single_system_audit(client, admin_headers, active_second_attempt, monkeypatch):
    from app.services.assessment_autorevoke import sweep_expired_assessment_participants

    journey = active_second_attempt
    _status(journey["first_session_id"], "submitted")
    _age_journey(journey, monkeypatch)
    real_projection = runs._ensure_revoked_session_projection

    def fail_projection(*args, **kwargs):
        raise RuntimeError("interrupted")

    monkeypatch.setattr(runs, "_ensure_revoked_session_projection", fail_projection)
    with pytest.raises(RuntimeError):
        sweep_expired_assessment_participants()
    monkeypatch.setattr(runs, "_ensure_revoked_session_projection", real_projection)
    participant = store.assessment_participants[UUID(journey["second_participant_id"])]
    response = client.post(
        f"/v1/assessment-runs/{participant['run_id']}/participants/{participant['id']}/revoke",
        headers=admin_headers, json={"reason": "staff retry"},
    )
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        audits = db.scalars(select(AuditLogModel).where(
            AuditLogModel.action == "revoke", AuditLogModel.resource_id == participant["id"],
        )).all()
        assert [(row.actor_role, row.metadata_json["reason"]) for row in audits] == [("system", "autorevoke_24h")]


def test_finished_journey_keeps_task2_debrief_link(client, active_second_attempt, monkeypatch):
    journey = active_second_attempt
    _status(journey["first_session_id"], "scored")
    _status(journey["second_session_id"], "scored")
    _age_journey(journey, monkeypatch)
    first = store.assessment_participants[UUID(journey["first_participant_id"])]
    url, _, session_id = attempts._ensure_next_assessment_attempt(
        first, session_id=UUID(journey["first_session_id"]), tenant_id="tenant_a",
    )
    assert url is None
    assert session_id == journey["second_session_id"]


def test_sweep_isolates_missing_clock_and_revokes_other_participants(
    client, admin_headers, provisioned_second_attempt, monkeypatch, caplog,
):
    from app.services.assessment_autorevoke import sweep_expired_assessment_participants
    from test_assessment_run_lifecycle import _create_run, _add_participant, _token

    journey = provisioned_second_attempt
    run = _create_run(client, admin_headers)
    good = _add_participant(client, admin_headers, run["id"])
    assert client.post("/v1/assessment-launch", json={"token": _token(good)}).status_code == 201
    _age_journey(journey, monkeypatch, hours=25)
    with SessionLocal() as db:
        db.get(AssessmentParticipantModel, journey["first_participant_id"]).launched_at = None
        db.commit()
    with pytest.raises(RuntimeError, match="assessment_autorevoke_participant_failures:2"):
        sweep_expired_assessment_participants()
    assert store.assessment_participants[UUID(good["id"])]["revoked_at"]
    bad = store.assessment_participants[UUID(journey["first_participant_id"]) ]
    with pytest.raises(RuntimeError, match="assessment_journey_start_missing"):
        access.assessment_journey_expired(bad)
    failures = [record.message for record in caplog.records if "assessment_autorevoke_participant_failed" in record.message]
    assert len(failures) == 2
    assert all("RuntimeError" in line for line in failures)
    assert all(bad["participant_email"] not in line for line in failures)


@pytest.mark.parametrize("launched_workspace_session", ["self_reflection"], indirect=True)
@pytest.mark.parametrize("entry", ["sweep", "session", "self-assessment", "self-reflection", "debrief"])
def test_timebox_freezes_before_journey_expiry(client, launched_workspace_session, monkeypatch, entry):
    from app.repositories import session_clock
    from app.services.assessment_autorevoke import sweep_expired_assessment_participants
    from app.services.score_submission import get_submit_owned_live_score_job

    session_id = UUID(launched_workspace_session["session_id"])
    session = session_repository.get_session(session_id)
    participant_id = UUID(session.policy["assessment_participant_id"])
    first = store.assessment_participants[participant_id]
    future = clock._parse_datetime(first["launched_at"]) + timedelta(hours=24)
    freeze_run_time(monkeypatch, lambda: future)
    monkeypatch.setattr(session_clock, "_now", lambda: future)
    if entry == "sweep":
        assert sweep_expired_assessment_participants() == 0
    else:
        path = f"/v1/sessions/{session_id}" if entry == "session" else f"/v1/assessment-sessions/{session_id}/{entry}"
        response = client.get(path, headers=launched_workspace_session["headers"])
        assert response.status_code == (409 if entry == "debrief" else 200), response.text
        if entry == "session":
            assert response.json()["status"] == "submitted"
    assert session_repository.get_session(session_id).status == "submitted"
    assert session_repository.get_session(session_id).submit_source == ("autorevoke" if entry == "sweep" else "timebox")
    assert not store.assessment_participants[participant_id]["revoked_at"]
    assert get_submit_owned_live_score_job("tenant_a", session_id=str(session_id)) is not None
    assert not any(event["event_type"] == "session_voided" for event in session_repository.list_events(session_id))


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


@pytest.mark.parametrize("terminal", ["completed", "revoked"])
def test_finished_journeys_are_not_loaded(client, active_second_attempt, monkeypatch, terminal):
    from app.services import assessment_autorevoke

    journey = active_second_attempt
    _age_journey(journey, monkeypatch)
    if terminal == "completed":
        _status(journey["first_session_id"], "scored")
        _status(journey["second_session_id"], "submitted")
    else:
        assert assessment_autorevoke.sweep_expired_assessment_participants() == 2

    def unexpected_payload(row):
        pytest.fail("finished journey loaded")

    monkeypatch.setattr(assessment_autorevoke, "_participant_payload_from_row", unexpected_payload)
    assert assessment_autorevoke.sweep_expired_assessment_participants() == 0
