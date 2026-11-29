"""L541: re-entry of an open session frozen on a retired protocol refuses before any seed or write.

So does a new Task 2 whose source Task 1 is frozen on a retired protocol."""

from copy import deepcopy
from datetime import timedelta
from uuid import UUID

import pytest
from assessment_run_helpers import freeze_run_time
from helpers import create_two_attempt_candidate_workspace_family
from retired_rows import RETIRED, detail, freeze_retired_protocol
from test_study_entry import CONNECT_IDS

from app.core.assessment_runs_common import _parse_datetime
from app.core.config import get_settings
from app.repositories import session_clock
from app.repositories.runtime import case_repository, session_repository
from app.repositories.store import store
from app.services import assessment_runs_attempts as run_attempts
from app.services import assessment_runs_records as run_records
from app.services.score_submission import get_submit_owned_live_score_job


def _launch(client, admin_headers, *, timebox=False, study_entry=None):
    """Launch a participant; with a monkeypatch as study_entry, the participant arrives through the study entry."""
    family = create_two_attempt_candidate_workspace_family()
    if timebox:
        # The timebox flows from governance duration_minutes into the session policy at launch.
        family = family.model_copy(update={"governance_policy": {**family.governance_policy, "duration_minutes": 45}})
        case_repository.save_task_family(family)
    run = client.post("/v1/assessment-runs", headers=admin_headers, json={
        "title": "Retired re-entry", "task_family_id": str(family.id), "panel_study": study_entry is not None,
        "policy": {"condition_assignment": "fixed", "feedback_condition": "ai_feedback"},
    }).json()
    if study_entry is None:
        participant = client.post(f"/v1/assessment-runs/{run['id']}/participants", headers=admin_headers, json={
            "participant_label": "Retired Candidate", "participant_email": "retired-reentry@example.test",
        }).json()
    else:
        study_entry.setattr(get_settings(), "study_entry_tenant_id", "tenant_a")
        study_entry.setattr(get_settings(), "study_entry_run_id", run["id"])
        entered = client.post("/v1/assessment-study-entry", json=CONNECT_IDS)
        assert entered.status_code == 201, entered.text
        # The entry answers only the start URL; the run holds this one participant.
        participant = entered.json() | {"id": next(iter(store.assessment_participants.values()))["id"]}
    token = participant["start_url"].split("token=", 1)[1]
    launched = client.post("/v1/assessment-launch", json={"token": token})
    assert launched.status_code == 201, launched.text
    if timebox:
        # The preflight starts the session clock.
        started = client.post(
            f"/v1/sessions/{launched.json()['session_id']}/events",
            headers={"Authorization": f"Bearer {launched.json()['access_token']}"},
            json={"events": [{"event_type": "candidate_preflight_acknowledged", "payload": {}},
                             {"event_type": "preflight_completed", "payload": {"source": "cowork_preflight"}}]},
        )
        assert started.status_code == 202, started.text
    return token, UUID(participant["id"]), UUID(launched.json()["session_id"])


@pytest.mark.parametrize("protocol", RETIRED)
def test_reentry_of_an_open_retired_session_refuses_before_any_write(client, admin_headers, monkeypatch, protocol):
    token, participant_id, session_id = _launch(client, admin_headers)
    freeze_retired_protocol(session_id, protocol=protocol)
    seeds = []
    monkeypatch.setattr("app.services.assessment_reentry.seed_generated_source_pack_workspace",
                        lambda *args: seeds.append(args))

    replayed = client.post("/v1/assessment-launch", json={"token": token})

    assert replayed.status_code == 409, replayed.text
    assert (replayed.json()["error_code"], replayed.json()["detail"]) == (
        "scoring_protocol_retired", detail(protocol, dump=True))
    assert seeds == []
    assert "replay_attempted_at" not in (store.assessment_participants[participant_id].get("launch_metadata") or {})


@pytest.mark.parametrize("protocol", RETIRED)
@pytest.mark.parametrize("entry", ["launch", "study_entry"])
def test_reentry_of_an_expired_open_retired_session_refuses_before_the_expiry_freeze(
        client, admin_headers, monkeypatch, protocol, entry):
    study_entry = monkeypatch if entry == "study_entry" else None
    token, participant_id, session_id = _launch(client, admin_headers, timebox=True, study_entry=study_entry)
    freeze_retired_protocol(session_id, protocol=protocol)
    # The journey and the session timebox have both run out; a launch would first freeze the open session.
    future = _parse_datetime(store.assessment_participants[participant_id]["launched_at"]) + timedelta(hours=24)
    freeze_run_time(monkeypatch, lambda: future)
    monkeypatch.setattr(session_clock, "_now", lambda: future)

    if study_entry is None:
        replayed = client.post("/v1/assessment-launch", json={"token": token})
    else:
        # The study entry resume checks in the launch order: revocation, then the protocol, then expiry.
        replayed = client.post("/v1/assessment-study-entry", json=CONNECT_IDS)

    assert replayed.status_code == 409, replayed.text
    assert replayed.json()["detail"] == detail(protocol, dump=True)
    assert session_repository.get_session(session_id).status == "active"
    assert get_submit_owned_live_score_job("tenant_a", session_id=str(session_id)) is None
    assert "replay_attempted_at" not in (store.assessment_participants[participant_id].get("launch_metadata") or {})


@pytest.mark.parametrize("protocol", RETIRED)
def test_reentry_of_a_submitted_retired_session_keeps_its_final_state(client, admin_headers, protocol):
    token, _participant_id, session_id = _launch(client, admin_headers)
    session = session_repository.get_session(session_id)
    session_repository.save_session(session.model_copy(update={"status": "submitted"}))
    freeze_retired_protocol(session_id, protocol=protocol)

    replayed = client.post("/v1/assessment-launch", json={"token": token})

    assert replayed.status_code == 200, replayed.text
    assert replayed.json()["session_id"] == str(session_id)


@pytest.mark.parametrize("protocol", RETIRED)
def test_a_new_task2_on_a_retired_task1_refuses_before_any_write(client, admin_headers, protocol):
    _token, participant_id, session_id = _launch(client, admin_headers)
    # Task 1 meets every Task 2 gate, so only the retired protocol stops the launch.
    session_repository.append_events(session_id, [{"event_type": "candidate_preflight_acknowledged", "payload": {}}],
                                     producer="session_lifecycle")
    session_repository.append_events(session_id, [
        {"event_type": "self_reflection_submitted",
         "payload": {"attempt_index": 1, "did_well": "x" * 100, "improve_next": "y" * 100}},
        {"event_type": "feedback_reaction_submitted", "payload": {"usefulness": "very"}},
    ], producer="session_ingest")
    run_records.persist_assessment_submission(session_id, tenant_id="tenant_a")
    start_url, _label, _session = run_attempts._ensure_next_assessment_attempt(
        store.assessment_participants[participant_id], session_id=session_id, tenant_id="tenant_a")
    freeze_retired_protocol(session_id, protocol=protocol)
    [task2] = [row for row in store.assessment_participants.values() if row.get("source_session_id") == str(session_id)]
    before = deepcopy(task2)

    launched = client.post("/v1/assessment-launch", json={"token": start_url.split("token=", 1)[1]})

    assert launched.status_code == 409, launched.text
    assert launched.json()["detail"] == detail(protocol, dump=True)
    assert store.assessment_participants[UUID(task2["id"])] == before
