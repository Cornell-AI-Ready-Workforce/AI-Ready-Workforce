from __future__ import annotations

import pytest

from uuid import UUID

from app.services import assessment_runs, assessment_runs_assignment as assignment
from app.repositories.runtime import session_repository
from app.repositories.store import store
from retired_rows import RETIRED, detail, label, plant_family_protocol
from helpers import create_candidate_workspace_family, create_frozen_session, create_two_attempt_candidate_workspace_family


def _create_run(client, admin_headers, *, policy: dict | None = None, two_task=False) -> dict:
    family = create_two_attempt_candidate_workspace_family() if two_task else create_candidate_workspace_family()
    if policy is None and not two_task:
        policy = {'condition_assignment': 'fixed', 'feedback_condition': 'ai_feedback'}
    response = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Feedback condition run",
            "task_family_id": str(family.id),
            **({"policy": policy} if policy is not None else {}),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _add_participant(client, admin_headers, run_id: str, index: int) -> dict:
    response = client.post(
        f"/v1/assessment-runs/{run_id}/participants",
        headers=admin_headers,
        json={
            "participant_label": f"Condition Candidate {index}",
            "participant_email": f"condition-{index}@example.test",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _launch(client, participant: dict) -> dict:
    token = participant["start_url"].split("token=", 1)[1]
    response = client.post("/v1/assessment-launch", json={"token": token})
    assert response.status_code == 201, response.text
    return response.json()


def test_run_policy_defaults_to_randomized_assignment_with_bonus_on(
    client,
    admin_headers,
) -> None:
    run = _create_run(client, admin_headers, two_task=True)

    assert run["policy"]["feedback_condition"] == "ai_feedback"
    assert run["policy"]["condition_assignment"] == "randomized"
    assert run["policy"]["improvement_bonus"] is True  # owner decision 2026-09-08: on for every new run


def test_bonus_policy_patch_is_frozen_at_session_launch(client, admin_headers) -> None:
    run = _create_run(client, admin_headers)
    first = _launch(client, _add_participant(client, admin_headers, run["id"], 1))
    patched = client.patch(
        f"/v1/assessment-runs/{run['id']}",
        headers=admin_headers,
        json={"policy": {"improvement_bonus": False}},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["policy"]["improvement_bonus"] is False
    second = _launch(client, _add_participant(client, admin_headers, run["id"], 2))
    assert session_repository.get_session(UUID(first["session_id"])).policy["improvement_bonus"] is True
    assert session_repository.get_session(UUID(second["session_id"])).policy["improvement_bonus"] is False


def test_randomized_two_task_launch_assigns_each_participant_by_simple_random_choice(
    client, admin_headers, monkeypatch,
) -> None:
    arms = ("self_reflection", "ai_feedback", "ai_feedback_chat")
    choices = iter(arms)
    def choose(options):
        assert tuple(options) == arms
        return next(choices)
    monkeypatch.setattr(assignment.secrets, "choice", choose)
    run = _create_run(client, admin_headers, two_task=True, policy={"condition_assignment": "randomized"})
    for index, condition in enumerate(arms):
        launch = _launch(client, _add_participant(client, admin_headers, run["id"], index))
        session = session_repository.get_session(UUID(launch["session_id"]))
        assert session.policy["feedback_condition"] == condition
        assert session.instrument_snapshot["flow_config"].get("scoring_protocol") == "steps_v1"


@pytest.mark.parametrize("policy", [
    {"condition_assignment": "randomized"},
    {"condition_assignment": "fixed", "feedback_condition": "self_reflection"},
])
def test_single_task_launch_assigns_ai_feedback(client, admin_headers, monkeypatch, policy) -> None:
    """L550: a single-attempt session is assigned ai_feedback; the session and the participant row record it."""
    monkeypatch.setattr(assignment.secrets, "choice", lambda options: "self_reflection")
    run = _create_run(client, admin_headers)
    # Existing runs keep L550 at launch; new single-task runs now refuse these arms.
    run_id = UUID(run['id'])
    stored_run = store.assessment_runs[run_id]
    store.assessment_runs[run_id] = {**stored_run, 'policy': {**stored_run['policy'], **policy}}
    launch = _launch(client, _add_participant(client, admin_headers, run["id"], 1))

    session = session_repository.get_session(UUID(launch["session_id"]))
    assert (session.policy["attempt_role"], session.policy["feedback_condition"]) == ("single", "ai_feedback")
    participant = client.get(f"/v1/assessment-runs/{run['id']}", headers=admin_headers).json()["participants"][0]
    assert participant["feedback_condition"] == "ai_feedback"
    stored = store.assessment_participants[UUID(participant["id"])]["feedback_condition"]
    assert stored == ("ai_feedback" if policy["condition_assignment"] == "randomized" else None)


def test_single_task_launch_accepts_fixed_chat_arm(client, admin_headers):
    run = _create_run(client, admin_headers, policy={
        'condition_assignment': 'fixed', 'feedback_condition': 'ai_feedback_chat'})
    launch = _launch(client, _add_participant(client, admin_headers, run['id'], 1))
    session = session_repository.get_session(UUID(launch['session_id']))
    assert session is not None
    assert session.policy['attempt_role'] == 'single'
    assert session.policy['feedback_condition'] == 'ai_feedback_chat'


@pytest.mark.parametrize("protocol", RETIRED, ids=label)
def test_a_retired_family_launches_and_creates_no_session(client, admin_headers, protocol):
    """L541: launch and staff session creation refuse a family on a retired protocol before any session exists,
    and before the missing scoring unit check."""
    from sqlalchemy import func, select

    from app.db.session import SessionLocal
    from app.models.instruments import TaskFamilyModel
    from app.models.sessions import SessionModel

    run = _create_run(client, admin_headers)
    # Issuance refuses a retired family too, so the link is issued before the family retires.
    participant = _add_participant(client, admin_headers, run["id"], 1)
    plant_family_protocol(run["task_family_id"], protocol=protocol)
    with SessionLocal.begin() as db:
        # {} is no scoring unit: the protocol refusal comes first.
        db.get(TaskFamilyModel, run["task_family_id"]).scoring_config = {}
    launched = client.post("/v1/assessment-launch", json={"token": participant["start_url"].split("token=", 1)[1]})
    created = client.post("/v1/sessions", headers=admin_headers,
                          json={"task_family_id": run["task_family_id"], "candidate_id": "retired-candidate"})
    for response in (launched, created):
        assert response.status_code == 409, response.text
        assert (response.json()["error_code"], response.json()["detail"]) == (
            "scoring_protocol_retired", detail(protocol, dump=True))
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(SessionModel)) == 0


def test_randomized_relaunch_keeps_first_assignment_and_chooses_once(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    choice_calls: list[tuple[str, ...]] = []

    def choose_self_reflection(options) -> str:
        choice_calls.append(tuple(options))
        return "self_reflection"

    monkeypatch.setattr(
        assignment.secrets,
        "choice",
        choose_self_reflection,
    )
    run = _create_run(
        client,
        admin_headers,
        policy={"condition_assignment": "randomized"},
        two_task=True,
    )
    participant = _add_participant(client, admin_headers, run["id"], 1)
    token = participant["start_url"].split("token=", 1)[1]

    first_response = client.post("/v1/assessment-launch", json={"token": token})
    second_response = client.post("/v1/assessment-launch", json={"token": token})

    assert first_response.status_code == 201, first_response.text
    assert second_response.status_code == 200, second_response.text
    first_launch = first_response.json()
    second_launch = second_response.json()
    assert second_launch["session_id"] == first_launch["session_id"]
    session = session_repository.get_session(UUID(second_launch["session_id"]))
    assert session is not None
    assert session.policy["feedback_condition"] == "self_reflection"
    assert choice_calls == [("self_reflection", "ai_feedback", "ai_feedback_chat")]


def test_policy_patch_does_not_reassign_launched_session(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run = _create_run(
        client,
        admin_headers,
        policy={
            "condition_assignment": "fixed",
            "feedback_condition": "self_reflection",
        },
        two_task=True,
    )
    participant = _add_participant(client, admin_headers, run["id"], 1)
    launch = _launch(client, participant)

    patched = client.patch(
        f"/v1/assessment-runs/{run['id']}",
        headers=admin_headers,
        json={"policy": {"feedback_condition": "ai_feedback"}},
    )

    assert patched.status_code == 200, patched.text
    assert patched.json()["policy"]["feedback_condition"] == "ai_feedback"
    session = session_repository.get_session(UUID(launch["session_id"]))
    assert session.policy["feedback_condition"] == "self_reflection"


def test_dashboard_participant_feedback_condition_tracks_launched_session(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run = _create_run(
        client,
        admin_headers,
        policy={
            "condition_assignment": "fixed",
            "feedback_condition": "self_reflection",
        },
        two_task=True,
    )
    participant = _add_participant(client, admin_headers, run["id"], 1)

    before = client.get(f"/v1/assessment-runs/{run['id']}", headers=admin_headers)
    assert before.status_code == 200, before.text
    assert before.json()["participants"][0]["feedback_condition"] is None

    _launch(client, participant)
    after = client.get(f"/v1/assessment-runs/{run['id']}", headers=admin_headers)
    assert after.status_code == 200, after.text
    assert after.json()["participants"][0]["feedback_condition"] == "self_reflection"


def test_dashboard_legacy_session_does_not_invent_feedback_condition(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run = _create_run(client, admin_headers)
    launch = _launch(
        client,
        _add_participant(client, admin_headers, run["id"], 1),
    )
    session = session_repository.get_session(UUID(launch["session_id"]))
    assert session is not None
    session_repository.save_session(
        session.model_copy(
            update={
                "policy": {
                    key: value
                    for key, value in session.policy.items()
                    if key != "feedback_condition"
                }
            }
        )
    )

    dashboard = client.get(
        f"/v1/assessment-runs/{run['id']}",
        headers=admin_headers,
    )

    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["participants"][0]["feedback_condition"] is None


def test_legacy_session_runtime_uses_ai_feedback_condition() -> None:
    session = create_frozen_session(policy={"attempt_index": 1})

    assert assessment_runs._session_feedback_condition(session) == "ai_feedback"


def test_closed_run_refuses_policy_patch(client, admin_headers) -> None:
    run = _create_run(client, admin_headers)
    closed = client.patch(
        f"/v1/assessment-runs/{run['id']}",
        headers=admin_headers,
        json={"status": "closed"},
    )
    assert closed.status_code == 200, closed.text

    response = client.patch(
        f"/v1/assessment-runs/{run['id']}",
        headers=admin_headers,
        json={"policy": {"feedback_condition": "self_reflection"}},
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "assessment run is closed"


def test_run_patch_rejects_empty_body(client, admin_headers) -> None:
    run = _create_run(client, admin_headers)

    response = client.patch(f"/v1/assessment-runs/{run['id']}", headers=admin_headers, json={})

    assert response.status_code == 422, response.text


def test_chat_arm_runtime_and_framework():
    import pytest
    from app.schemas.contracts import AssessmentRunPolicy
    from app.services.fluency_framework import adaptive_flexibility_definition
    assert AssessmentRunPolicy(feedback_condition="ai_feedback_chat").feedback_condition == "ai_feedback_chat"
    from types import SimpleNamespace
    session = SimpleNamespace(policy={"feedback_condition": "ai_feedback_chat"})
    assert assessment_runs._session_feedback_condition(session) == "ai_feedback_chat"
    assert adaptive_flexibility_definition("ai_feedback_chat") == adaptive_flexibility_definition("ai_feedback")
    with pytest.raises(ValueError):
        adaptive_flexibility_definition("unknown")


@pytest.mark.parametrize("improvement_bonus", [True])
def test_legacy_debrief_has_no_moves_bonus_reminder(improvement_bonus):
    from uuid import uuid4
    from app.schemas.contracts import AssessmentDebrief
    debrief = AssessmentDebrief(session_id=uuid4(), participant_id=uuid4(),
        participant_email="fixture@example.test", feedback_condition="ai_feedback",
        improvement_bonus=improvement_bonus, overall_score=0.5)
    assert debrief.bonus_reminder_variant is None
    assert debrief.model_dump(mode="json")["bonus_reminder_variant"] is None
