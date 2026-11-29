"""Five-point usefulness reactions stay outside scoring evidence."""

from __future__ import annotations

import pytest

from app.events.scoring_evidence import SCORING_EVIDENCE_RULES
from app.repositories.runtime import session_repository
from helpers import create_candidate_workspace_family
from family_unit import attach_unit
from steps_served import serve_steps

# test_feedback_instances import the scoring step as _score.
_score = serve_steps


@pytest.fixture()
def submitted_assessment_session(client, admin_headers, monkeypatch) -> dict:

    family = create_candidate_workspace_family()
    attach_unit(family.id)
    created = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Reaction run",
            "task_family_id": str(family.id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert created.status_code == 201, created.text
    participant = client.post(
        f"/v1/assessment-runs/{created.json()['id']}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Reaction Candidate",
            "participant_email": "reaction-candidate@example.test",
        },
    )
    assert participant.status_code == 201, participant.text
    token = participant.json()["start_url"].split("token=", 1)[1]
    launched = client.post("/v1/assessment-launch", json={"token": token})
    assert launched.status_code == 201, launched.text
    body = launched.json()
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    session_id = body["session_id"]

    acknowledged = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=headers,
        json={
            "events": [
                {
                    "event_type": "candidate_preflight_acknowledged",
                    "payload": {
                    },
                },
                {
                    "event_type": "preflight_completed",
                    "payload": {"source": "cowork_preflight"},
                },
            ]
        },
    )
    assert acknowledged.status_code == 202, acknowledged.text
    return {"session_id": session_id, "headers": headers, "run_id": created.json()["id"]}


def _submit(client, session_ctx) -> None:
    from app.schemas.sessions import Session

    session = session_repository.get_session(session_ctx["session_id"])
    payload = session.model_dump(mode="json")
    payload["instrument_snapshot"] = session.instrument_snapshot
    payload["status"] = "submitted"
    session_repository.save_session(Session.model_validate(payload))
    from helpers import submit_self_assessment
    submit_self_assessment(client, session_ctx["session_id"], session_ctx["headers"])


def test_reaction_refuses_before_submission(
    client, submitted_assessment_session
) -> None:
    session_id = submitted_assessment_session["session_id"]
    headers = submitted_assessment_session["headers"]

    early = client.post(
        f"/v1/assessment-sessions/{session_id}/feedback-reaction",
        headers=headers,
        json={"usefulness": "very"},
    )
    assert early.status_code == 409, early.text


def test_second_reaction_conflicts(client, submitted_assessment_session) -> None:
    session_id = submitted_assessment_session["session_id"]
    headers = submitted_assessment_session["headers"]
    _submit(client, submitted_assessment_session)
    serve_steps(session_id)

    first = client.post(
        f"/v1/assessment-sessions/{session_id}/feedback-reaction",
        headers=headers,
        json={"usefulness": "slightly"},
    )
    assert first.status_code == 201, first.text
    second = client.post(
        f"/v1/assessment-sessions/{session_id}/feedback-reaction",
        headers=headers,
        json={"usefulness": "very"},
    )
    assert second.status_code == 409, second.text
    assert "feedback_reaction_already_recorded" in second.text


def test_reaction_is_never_scoring_evidence() -> None:
    assert "feedback_reaction_submitted" not in SCORING_EVIDENCE_RULES


def test_debrief_reports_reaction_state(
    client, submitted_assessment_session
) -> None:
    session_id = submitted_assessment_session["session_id"]
    headers = submitted_assessment_session["headers"]
    _submit(client, submitted_assessment_session)
    serve_steps(session_id)

    before = client.get(
        f"/v1/assessment-sessions/{session_id}/debrief", headers=headers
    )
    assert before.status_code == 200, before.text
    assert before.json()["feedback_condition"] == "ai_feedback"
    assert before.json()["feedback_reaction_recorded"] is False

    recorded = client.post(
        f"/v1/assessment-sessions/{session_id}/feedback-reaction",
        headers=headers,
        json={"usefulness": "slightly"},
    )
    assert recorded.status_code == 201, recorded.text

    after = client.get(
        f"/v1/assessment-sessions/{session_id}/debrief", headers=headers
    )
    assert after.status_code == 200, after.text
    assert after.json()["feedback_reaction_recorded"] is True


def test_concurrent_second_write_conflicts_via_unique_type(
    client, submitted_assessment_session, monkeypatch
) -> None:
    """The unique-type append is the race authority: even when the
    pre-existing-event check is bypassed (as in a concurrent POST), the
    second write inserts nothing and 409s."""
    session_id = submitted_assessment_session["session_id"]
    headers = submitted_assessment_session["headers"]
    _submit(client, submitted_assessment_session)
    serve_steps(session_id)

    first = client.post(
        f"/v1/assessment-sessions/{session_id}/feedback-reaction",
        headers=headers,
        json={"usefulness": "very"},
    )
    assert first.status_code == 201, first.text

    from uuid import UUID

    from fastapi import HTTPException

    from app.services.assessment_runs import record_feedback_reaction

    session = session_repository.get_session(session_id)
    with pytest.raises(HTTPException) as caught:
        record_feedback_reaction(
            session_id=UUID(session_id),
            tenant_id=session.tenant_id,
            candidate_id=session.candidate_id,
            usefulness="slightly",
        )
    assert caught.value.detail == "feedback_reaction_already_recorded"
    reaction_events = [
        event
        for event in session_repository.list_events(session_id)
        if event.get("event_type") == "feedback_reaction_submitted"
    ]
    assert len(reaction_events) == 1
    assert reaction_events[0]["payload"] == {"usefulness": "very"}


def test_reaction_refuses_non_assessment_session(client, candidate_headers) -> None:
    """Same 404 oracle as the debrief: no assessment participant, no reaction."""
    from helpers import create_frozen_session

    session = create_frozen_session(status="submitted")
    response = client.post(
        f"/v1/assessment-sessions/{session.id}/feedback-reaction",
        headers=candidate_headers,
        json={"usefulness": "very"},
    )
    assert response.status_code == 404, response.text


def test_reaction_refuses_wrong_candidate(
    client, submitted_assessment_session
) -> None:
    from app.core.security import issue_access_token

    session_id = submitted_assessment_session["session_id"]
    _submit(client, submitted_assessment_session)
    serve_steps(session_id)

    intruder = issue_access_token(
        role="candidate", user_id="someone_else", tenant_id="tenant_a"
    ).access_token
    response = client.post(
        f"/v1/assessment-sessions/{session_id}/feedback-reaction",
        headers={"Authorization": f"Bearer {intruder}"},
        json={"usefulness": "very"},
    )
    assert response.status_code == 404, response.text


def test_control_task_one_reaction_is_accepted(
    client, submitted_assessment_session
) -> None:
    session_id = submitted_assessment_session["session_id"]
    headers = submitted_assessment_session["headers"]
    session = session_repository.get_session(session_id)
    assert session is not None
    session_repository.save_session(
        session.model_copy(
            update={
                "policy": {
                    **session.policy,
                    "attempt_index": 1,
                    "feedback_condition": "self_reflection",
                }
            }
        )
    )
    _submit(client, submitted_assessment_session)
    serve_steps(session_id)

    response = client.post(
        f"/v1/assessment-sessions/{session_id}/feedback-reaction",
        headers=headers,
        json={"usefulness": "very"},
    )

    assert response.status_code == 201, response.text


def test_final_debrief_withholds_completion_until_reaction(
    client, submitted_assessment_session, monkeypatch
) -> None:
    """D88 mandatory reaction: the panel completion pair is only issued once
    this session's reaction is recorded."""
    from app.services import assessment_runs as service

    session_id = submitted_assessment_session["session_id"]
    headers = submitted_assessment_session["headers"]
    _submit(client, submitted_assessment_session)
    serve_steps(session_id)

    monkeypatch.setattr(
        service,
        "panel_completion_for_session",
        lambda **kwargs: ("COMPLETION123", "https://connect.example/complete"),
    )

    before = client.get(
        f"/v1/assessment-sessions/{session_id}/debrief", headers=headers
    )
    assert before.status_code == 200, before.text
    assert before.json()["completion_code"] is None
    assert before.json()["completion_redirect_url"] is None

    recorded = client.post(
        f"/v1/assessment-sessions/{session_id}/feedback-reaction",
        headers=headers,
        json={"usefulness": "very"},
    )
    assert recorded.status_code == 201, recorded.text

    after = client.get(
        f"/v1/assessment-sessions/{session_id}/debrief", headers=headers
    )
    assert after.status_code == 200, after.text
    assert after.json()["completion_code"] == "COMPLETION123"
    assert after.json()["completion_redirect_url"] == "https://connect.example/complete"


def test_final_study_debrief_redirect_includes_connect_and_session_ids(
    client, submitted_assessment_session, monkeypatch
) -> None:
    from uuid import UUID

    from app.core.config import get_settings
    from app.core.principal_context import PrincipalContext, with_principal
    from app.services import assessment_runs_records as run_records
    from app.repositories.store import store

    session_id = submitted_assessment_session["session_id"]
    headers = submitted_assessment_session["headers"]
    run_id = submitted_assessment_session["run_id"]
    participant = next(
        payload
        for payload in store.assessment_participants.values()
        if payload.get("session_id") == session_id
    )
    connect_ids = {
        "participant_id": "connect-participant",
        "assignment_id": "connect-assignment",
        "project_id": "connect-project",
    }
    with with_principal(
        PrincipalContext(
            tenant_id="tenant_a",
            user_id="admin_1",
            actor_type="staff",
            roles=("admin",),
        )
    ):
        _, updated = run_records._update_active_participant(
            UUID(participant["id"]),
            tenant_id="tenant_a",
            updates={
                "attempt_role": "final_memo",
                "attempt_index": 2,
                "launch_metadata": {
                    **participant["launch_metadata"],
                    "external_ref": connect_ids,
                },
            },
        )
    assert updated is True
    session = session_repository.get_session(session_id)
    assert session is not None
    session_repository.save_session(
        session.model_copy(update={"policy": {**session.policy, "panel_study": True}})
    )
    settings = get_settings()
    monkeypatch.setattr(settings, "study_entry_run_id", run_id)
    monkeypatch.setattr(
        settings,
        "study_completion_redirect_url",
        "https://survey.example.test/post-assessment",
    )
    monkeypatch.setattr(settings, "study_completion_code", "CONNECT-CODE")
    _submit(client, submitted_assessment_session)
    serve_steps(session_id)
    recorded = client.post(
        f"/v1/assessment-sessions/{session_id}/feedback-reaction",
        headers=headers,
        json={"usefulness": "very"},
    )
    assert recorded.status_code == 201, recorded.text

    response = client.get(
        f"/v1/assessment-sessions/{session_id}/debrief", headers=headers
    )

    assert response.status_code == 200, response.text
    assert response.json()["completion_code"] is None
    assert response.json()["completion_redirect_url"] == (
        "https://survey.example.test/post-assessment"
        "?participantId=connect-participant&assignmentId=connect-assignment"
        "&projectId=connect-project"
        f"&platformSessionId={session_id}"
    )


@pytest.mark.parametrize("usefulness", [
        "not_at_all",
        "extremely",
    ])
def test_reaction_accepts_each_usefulness_choice(client, submitted_assessment_session, usefulness) -> None:
    context = submitted_assessment_session
    _submit(client, context)
    serve_steps(context["session_id"])
    response = client.post(f"/v1/assessment-sessions/{context['session_id']}/feedback-reaction",
                           headers=context["headers"], json={"usefulness": usefulness})
    assert response.status_code == 201, response.text


@pytest.mark.parametrize("payload", [{"useful": "yes"}, {"usefulness": "very", "comment": "short"}, {"usefulness": "maybe"}])
def test_reaction_rejects_old_and_invalid_bodies(client, submitted_assessment_session, payload) -> None:
    context = submitted_assessment_session
    response = client.post(f"/v1/assessment-sessions/{context['session_id']}/feedback-reaction",
                           headers=context["headers"], json=payload)
    assert response.status_code == 422, response.text


def test_reaction_requires_report_after_submission(client, submitted_assessment_session) -> None:
    context = submitted_assessment_session
    _submit(client, context)
    response = client.post(f"/v1/assessment-sessions/{context['session_id']}/feedback-reaction",
                           headers=context["headers"], json={"usefulness": "moderately"})
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "feedback_reaction_not_available"
