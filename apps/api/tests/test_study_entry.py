"""Study-URL entry (WS19 P-7): Connect/Qualtrics arrival mints a resumable launch.

Participants arrive from the Qualtrics survey carrying three pseudonymous
CloudResearch Connect IDs. ``POST /v1/assessment-study-entry`` resolves the
target tenant/run from server config (never from the request), derives a
deterministic launch token so a re-click resumes the same participant, and
stores the Connect IDs in ``launch_metadata.external_ref``.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.services import (
    assessment_runs_attempts as run_attempts,
    assessment_runs_lifecycle as run_lifecycle,
    assessment_runs_records as run_records,
    assessment_runs_entry as run_entry,
)
from app.repositories.runtime import case_repository, source_pack_repository
from app.repositories.store import store
from helpers import create_candidate_workspace_family
from app.repositories.runtime import session_repository


CONNECT_IDS = {
    "participant_id": "cnct7f3b9921179a",
    "assignment_id": "asgn58c174ca4b38",
    "project_id": "019ff6ac-58c1-74ca-ab38-8bba067d7e4f",
}


def test_revoked_connect_reentry_cannot_create_another_participant(
    client, admin_headers, study_entry_configured,
):
    entered = client.post("/v1/assessment-study-entry", json=CONNECT_IDS)
    assert entered.status_code == 201
    participant = next(iter(store.assessment_participants.values()))
    revoked = client.post(
        f"/v1/assessment-runs/{study_entry_configured}/participants/{participant['id']}/revoke",
        headers=admin_headers, json={"reason": "autorevoke_24h"},
    )
    assert revoked.status_code == 200, revoked.text
    resumed = client.post("/v1/assessment-study-entry", json=CONNECT_IDS)
    assert resumed.status_code == 410, resumed.text
    assert resumed.json()["detail"] == "assessment participant access was revoked"
    assert len(list(store.assessment_participants.values())) == 1


def _create_run(
    client,
    admin_headers,
    *,
    panel_study: bool = True,
    policy: dict[str, object] | None = None,
) -> str:
    family = create_candidate_workspace_family()
    created = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Connect pilot run",
            "task_family_id": str(family.id),
            "panel_study": panel_study,
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
                **(policy or {}),
            },
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


def _create_two_attempt_family():
    family = create_candidate_workspace_family()
    baseline_attempt = family.flow_config.attempts[0]
    baseline_pack = source_pack_repository.get_pack(
        UUID(str(baseline_attempt.source_pack_id))
    )
    assert baseline_pack is not None
    next_pack = baseline_pack.model_copy(
        deep=True,
        update={
            "id": uuid4(),
            "title": "Near-transfer candidate workspace pack",
            "materials": [
                material.model_copy(
                    update={"content": f"Near-transfer: {material.content}"}
                )
                for material in baseline_pack.materials
            ],
            "permissions": {
                **baseline_pack.permissions,
                "source_pack_variant": "near_transfer",
            },
        },
    )
    source_pack_repository.save_pack(next_pack)
    next_variant = family.variants[0].model_copy(
        update={
            "id": uuid4(),
            "prompt": "Revise the output using the near-transfer evidence.",
        },
    )
    next_attempt = baseline_attempt.model_copy(
        update={
            "key": "attempt_2",
            "task_variant_id": next_variant.id,
            "pack_variant": "near_transfer",
            "source_pack_id": next_pack.id,
        },
    )
    family = family.model_copy(
        update={
            "variants": [family.variants[0], next_variant],
            "flow_config": family.flow_config.model_copy(
                update={
                    "attempt_mode": "two_attempt",
                    "allow_single_attempt": True,
                    "attempts": [baseline_attempt, next_attempt],
                }
            ),
        }
    )
    case_repository.save_task_family(family)
    return family


@pytest.fixture()
def study_entry_configured(client, admin_headers, monkeypatch) -> str:
    run_id = _create_run(client, admin_headers)
    settings = get_settings()
    monkeypatch.setattr(settings, "study_entry_tenant_id", "tenant_a")
    monkeypatch.setattr(settings, "study_entry_run_id", run_id)
    return run_id


@pytest.fixture()
def provisioned_second_attempt(client, admin_headers, monkeypatch) -> dict[str, str]:
    family = _create_two_attempt_family()
    created = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Connect two-attempt resume run",
            "task_family_id": str(family.id),
            "panel_study": True,
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert created.status_code == 201, created.text
    settings = get_settings()
    monkeypatch.setattr(settings, "study_entry_tenant_id", "tenant_a")
    monkeypatch.setattr(settings, "study_entry_run_id", created.json()["id"])

    entered = client.post("/v1/assessment-study-entry", json=CONNECT_IDS)
    assert entered.status_code == 201, entered.text
    stable_token = entered.json()["start_url"].split("token=", 1)[1]
    first_launch = client.post("/v1/assessment-launch", json={"token": stable_token})
    assert first_launch.status_code == 201, first_launch.text
    first_session_id = UUID(first_launch.json()["session_id"])
    session_repository.append_events(
        first_session_id,
        [
            {
                "event_type": "candidate_preflight_acknowledged",
                "payload": {
                },
            }
        ],
        producer="session_lifecycle",
    )
    run_records.persist_assessment_submission(
        first_session_id,
        tenant_id="tenant_a",
    )
    first_participant = next(
        payload
        for payload in store.assessment_participants.values()
        if payload.get("session_id") == str(first_session_id)
    )
    next_start_url, _label, next_session_id = run_attempts._ensure_next_assessment_attempt(
        first_participant,
        session_id=first_session_id,
        tenant_id="tenant_a",
    )
    assert next_start_url is not None
    assert next_session_id is None
    second_participant = next(
        payload
        for payload in store.assessment_participants.values()
        if payload.get("source_session_id") == str(first_session_id)
    )
    return {
        "stable_token": stable_token,
        "first_participant_id": first_launch.json()["participant_id"],
        "first_session_id": first_launch.json()["session_id"],
        "second_participant_id": second_participant["id"],
        "second_token": next_start_url.split("token=", 1)[1],
    }


@pytest.fixture()
def active_second_attempt(
    client,
    provisioned_second_attempt,
) -> dict[str, str]:
    session_repository.append_events(
        UUID(provisioned_second_attempt["first_session_id"]),
        [
            {
                "event_type": "self_reflection_submitted",
                "payload": {
                    "attempt_index": 1,
                    "did_well": "x" * 100,
                    "improve_next": "y" * 100,
                },
            },
            {
                "event_type": "feedback_reaction_submitted",
                "payload": {"usefulness": "very"},
            }
        ],
        producer="session_ingest",
    )
    second_launch = client.post(
        "/v1/assessment-launch",
        json={"token": provisioned_second_attempt["second_token"]},
    )
    assert second_launch.status_code == 201, second_launch.text
    return {
        **provisioned_second_attempt,
        "second_session_id": second_launch.json()["session_id"],
    }


def test_study_entry_resume_routes_to_source_feedback_before_reaction(
    client,
    provisioned_second_attempt,
) -> None:
    resumed = client.post("/v1/assessment-study-entry", json=CONNECT_IDS)
    assert resumed.status_code == 200, resumed.text

    launched = client.post(
        "/v1/assessment-launch",
        json={"token": provisioned_second_attempt["stable_token"]},
    )

    assert launched.status_code == 200, launched.text
    assert launched.json()["session_id"] == provisioned_second_attempt[
        "first_session_id"
    ]
    assert launched.json()["session_start_url"] == (
        f"/session/{provisioned_second_attempt['first_session_id']}/feedback"
    )


def test_study_entry_resume_launches_second_attempt_after_reaction(
    client,
    provisioned_second_attempt,
) -> None:
    session_repository.append_events(
        UUID(provisioned_second_attempt["first_session_id"]),
        [
            {
                "event_type": "self_reflection_submitted",
                "payload": {
                    "attempt_index": 1,
                    "did_well": "x" * 100,
                    "improve_next": "y" * 100,
                },
            },
            {
                "event_type": "feedback_reaction_submitted",
                "payload": {"usefulness": "very"},
            }
        ],
        producer="session_ingest",
    )

    launched = client.post(
        "/v1/assessment-launch",
        json={"token": provisioned_second_attempt["stable_token"]},
    )

    assert launched.status_code == 201, launched.text
    assert launched.json()["participant_id"] == provisioned_second_attempt[
        "second_participant_id"
    ]
    assert launched.json()["session_id"] != provisioned_second_attempt[
        "first_session_id"
    ]
    assert launched.json()["session_start_url"] == f"/session/{launched.json()['session_id']}/start"
    second_participant = next(
        payload
        for payload in store.assessment_participants.values()
        if payload["id"] == provisioned_second_attempt["second_participant_id"]
    )
    assert second_participant["launch_metadata"]["external_ref"] == CONNECT_IDS


def test_study_entry_resume_launches_active_second_attempt(
    client,
    active_second_attempt,
) -> None:
    resumed = client.post("/v1/assessment-study-entry", json=CONNECT_IDS)
    assert resumed.status_code == 200, resumed.text

    launched = client.post(
        "/v1/assessment-launch",
        json={"token": active_second_attempt["stable_token"]},
    )

    assert launched.status_code == 200, launched.text
    assert launched.json()["participant_id"] == active_second_attempt["second_participant_id"]
    assert launched.json()["session_id"] == active_second_attempt["second_session_id"]
    assert active_second_attempt["first_session_id"] not in launched.json()[
        "session_start_url"
    ]


def test_study_entry_resume_routes_submitted_final_attempt_to_feedback(
    client,
    active_second_attempt,
) -> None:
    run_records.persist_assessment_submission(
        UUID(active_second_attempt["second_session_id"]),
        tenant_id="tenant_a",
    )

    launched = client.post(
        "/v1/assessment-launch",
        json={"token": active_second_attempt["stable_token"]},
    )

    assert launched.status_code == 200, launched.text
    assert launched.json()["participant_id"] == active_second_attempt["second_participant_id"]
    assert launched.json()["session_start_url"] == (
        f"/session/{active_second_attempt['second_session_id']}/feedback"
    )


def test_study_entry_mints_launch_and_stores_connect_ids(
    client, study_entry_configured
) -> None:
    run_id = study_entry_configured

    entered = client.post("/v1/assessment-study-entry", json=CONNECT_IDS)
    assert entered.status_code == 201, entered.text
    start_url = entered.json()["start_url"]
    assert start_url.startswith("/assessment/start?token=")
    token = start_url.split("token=", 1)[1]

    launched = client.post("/v1/assessment-launch", json={"token": token})
    assert launched.status_code == 201, launched.text

    rows = [
        row
        for row in store.assessment_participants.values()
        if row.get("run_id") == run_id
    ]
    assert len(rows) == 1
    row = rows[0]
    assert row["launch_metadata"]["external_ref"] == {
        "participant_id": CONNECT_IDS["participant_id"],
        "assignment_id": CONNECT_IDS["assignment_id"],
        "project_id": CONNECT_IDS["project_id"],
    }
    # No email is collected on the Connect path; the stored address is a
    # synthetic placeholder, never rendered to the participant.
    assert row["participant_email"].endswith("@example.invalid")


def test_study_entry_resume_keeps_a1_only_participant_session(
    client,
    study_entry_configured,
) -> None:
    entered = client.post("/v1/assessment-study-entry", json=CONNECT_IDS)
    assert entered.status_code == 201, entered.text
    token = entered.json()["start_url"].split("token=", 1)[1]
    first_launch = client.post("/v1/assessment-launch", json={"token": token})
    assert first_launch.status_code == 201, first_launch.text

    resumed = client.post("/v1/assessment-study-entry", json=CONNECT_IDS)
    assert resumed.status_code == 200, resumed.text
    replayed = client.post("/v1/assessment-launch", json={"token": token})

    assert replayed.status_code == 200, replayed.text
    assert replayed.json()["participant_id"] == first_launch.json()["participant_id"]
    assert replayed.json()["session_id"] == first_launch.json()["session_id"]
    assert replayed.json()["session_start_url"] == first_launch.json()[
        "session_start_url"
    ]
    assert replayed.json()["session_start_url"] == f"/session/{first_launch.json()['session_id']}/start"


def test_study_entry_single_attempt_oral_run_does_not_require_reaction(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run_id = _create_run(
        client,
        admin_headers,
        policy={"oral_defense_required": True},
    )
    settings = get_settings()
    monkeypatch.setattr(settings, "study_entry_tenant_id", "tenant_a")
    monkeypatch.setattr(settings, "study_entry_run_id", run_id)
    entered = client.post("/v1/assessment-study-entry", json=CONNECT_IDS)
    assert entered.status_code == 201, entered.text
    token = entered.json()["start_url"].split("token=", 1)[1]
    first_launch = client.post("/v1/assessment-launch", json={"token": token})
    assert first_launch.status_code == 201, first_launch.text

    resumed = client.post("/v1/assessment-launch", json={"token": token})

    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["participant_id"] == first_launch.json()["participant_id"]
    assert resumed.json()["session_id"] == first_launch.json()["session_id"]
    assert resumed.json()["session_start_url"] == first_launch.json()[
        "session_start_url"
    ]


def test_study_entry_is_idempotent_per_connect_participant(
    client, study_entry_configured
) -> None:
    run_id = study_entry_configured

    first = client.post("/v1/assessment-study-entry", json=CONNECT_IDS)
    assert first.status_code == 201, first.text
    again = client.post("/v1/assessment-study-entry", json=CONNECT_IDS)
    assert again.status_code == 200, again.text
    assert again.json()["start_url"] == first.json()["start_url"]

    rows = [
        row
        for row in store.assessment_participants.values()
        if row.get("run_id") == run_id
    ]
    assert len(rows) == 1


def test_study_entry_rejects_mismatched_ids_for_known_participant(
    client, study_entry_configured
) -> None:
    """Knowing a participantId alone must not resume someone else's session:
    the stored external_ref must match in full, and a mismatch is
    indistinguishable from an unknown link."""
    run_id = study_entry_configured

    first = client.post("/v1/assessment-study-entry", json=CONNECT_IDS)
    assert first.status_code == 201, first.text

    hijack = client.post(
        "/v1/assessment-study-entry",
        json={**CONNECT_IDS, "assignment_id": "attacker-guess"},
    )
    assert hijack.status_code == 404
    assert "start_url" not in hijack.json()

    rows = [
        row
        for row in store.assessment_participants.values()
        if row.get("run_id") == run_id
    ]
    assert len(rows) == 1


def test_study_entry_concurrent_first_arrivals_resume_after_conflict(
    client, study_entry_configured, monkeypatch
) -> None:
    """A lost check-then-insert race (unique launch_token_hash) must resume
    the winner's row, not surface a 500."""
    real_create = run_lifecycle.create_assessment_participant
    calls = {"n": 0}

    def racing_create(**kwargs):
        result = real_create(**kwargs)
        if calls["n"] == 0:
            calls["n"] += 1
            # Simulate the loser of the race: our insert hit the unique
            # index because a concurrent request committed first.
            raise IntegrityError("insert", {}, Exception("duplicate key"))
        return result

    monkeypatch.setattr(
        run_entry, "create_assessment_participant", racing_create
    )
    response = client.post("/v1/assessment-study-entry", json=CONNECT_IDS)
    assert response.status_code == 200, response.text
    assert response.json()["start_url"].startswith("/assessment/start?token=")


def test_study_entry_rejects_blank_or_missing_ids(
    client, study_entry_configured
) -> None:
    for broken in (
        {**CONNECT_IDS, "participant_id": ""},
        {**CONNECT_IDS, "participant_id": "   "},
        {"assignment_id": "a", "project_id": "p"},
        {**CONNECT_IDS, "participant_id": "bad id with spaces"},
        {**CONNECT_IDS, "assignment_id": "x" * 200},
    ):
        response = client.post("/v1/assessment-study-entry", json=broken)
        assert response.status_code == 422, (broken, response.text)


def test_study_entry_unconfigured_fails_closed(client) -> None:
    settings = get_settings()
    assert settings.study_entry_run_id is None
    response = client.post("/v1/assessment-study-entry", json=CONNECT_IDS)
    assert response.status_code == 503
    assert "study entry is not configured" in response.json()["detail"]


def test_study_entry_closed_run_conflicts(
    client, admin_headers, study_entry_configured
) -> None:
    run_id = study_entry_configured
    closed = client.patch(
        f"/v1/assessment-runs/{run_id}",
        headers=admin_headers,
        json={"status": "closed"},
    )
    assert closed.status_code == 200, closed.text

    response = client.post("/v1/assessment-study-entry", json=CONNECT_IDS)
    assert response.status_code == 409


STUDY_RUN_ID = "2abc2def-2222-4abc-8def-22222222abcd"
SESSION_ID = "11111111-1111-1111-1111-111111111111"


def _configure_completion_pair(monkeypatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "study_entry_run_id", STUDY_RUN_ID)
    monkeypatch.setattr(
        settings,
        "study_completion_redirect_url",
        "https://connect.cloudresearch.com/participant/project/F000000001/complete",
    )
    monkeypatch.setattr(settings, "study_completion_code", "F000000001")


def test_study_entry_nonrace_integrity_error_propagates(
    client, study_entry_configured, monkeypatch
) -> None:
    """An IntegrityError with no winner row (FK/trigger/unrelated constraint)
    must propagate, not become a misleading 404."""

    def failing_create(**kwargs):
        raise IntegrityError("insert", {}, Exception("fk violation"))

    monkeypatch.setattr(
        run_entry, "create_assessment_participant", failing_create
    )
    with pytest.raises(IntegrityError):
        client.post("/v1/assessment-study-entry", json=CONNECT_IDS)




@pytest.mark.parametrize("condition, route", [("self_reflection", "reflection"), ("ai_feedback", "feedback")])
@pytest.mark.parametrize("reflection_recorded", [False, True])
def test_resume_gate_returns_to_arm_page(client, provisioned_second_attempt, condition, route, reflection_recorded) -> None:
    session_id = UUID(provisioned_second_attempt["first_session_id"])
    session = session_repository.get_session(session_id)
    session_repository.save_session(session.model_copy(update={
        "policy": {**session.policy, "feedback_condition": condition},
    }))
    if reflection_recorded:
        session_repository.append_events(session_id, [{
            "event_type": "self_reflection_submitted",
            "payload": {"attempt_index": 1, "did_well": "x" * 100, "improve_next": "y" * 100},
        }], producer="session_ingest")
    launched = client.post("/v1/assessment-launch", json={"token": provisioned_second_attempt["stable_token"]})
    assert launched.status_code == 200, launched.text
    assert launched.json()["session_start_url"] == f"/session/{session_id}/{route}"
