from __future__ import annotations

from uuid import UUID

import pytest

from app.events.scoring_evidence import scoring_evidence_projection
from app.services import (
    assessment_runs,
    assessment_runs_records as run_records,
    scoring,
)
from app.core import (
    assessment_runs_common as run_common,
)
from app.repositories.runtime import session_repository
from helpers import create_two_attempt_candidate_workspace_family, submit_self_assessment
from test_assessment_preview_sessions import _candidate_headers, _create_preview
from test_self_reflection import _answers, _launch_condition_session, _score, _set_status


@pytest.mark.parametrize('attempt_index,arm', [
    pytest.param(1, 'ai_feedback', id='1-ai_feedback'),
    pytest.param(1, 'self_reflection', id='1-self_reflection'),
    pytest.param(2, 'ai_feedback_chat', id='2-ai_feedback_chat'),
])
def test_self_assessment_round_trip(client, admin_headers, monkeypatch, arm, attempt_index):
    context = _launch_condition_session(client, admin_headers, monkeypatch, feedback_condition=arm)
    session_id = UUID(context["session_id"])
    session = session_repository.get_session(session_id)
    session_repository.save_session(session.model_copy(update={
        "status": "submitted", "policy": {**session.policy, "attempt_index": attempt_index},
    }))
    endpoint = f"/v1/assessment-sessions/{session_id}/self-assessment"
    before = client.get(endpoint, headers=context["headers"])
    assert before.status_code == 200, before.text
    assert before.json() == {
        "session_id": str(session_id), "attempt_index": attempt_index, "required": True, "recorded": None,
    }
    saved = client.post(endpoint, headers=context["headers"], json={"rating": 4, "comment": "  synthetic-comment  "})
    assert saved.status_code == 201, saved.text
    assert saved.json()["required"] is False
    assert saved.json()["recorded"] == {
        "rating": 4, "comment": "synthetic-comment", "recorded_at": saved.json()["recorded"]["recorded_at"],
    }
    assert saved.json()["recorded"]["recorded_at"]
    assert client.get(endpoint, headers=context["headers"]).json() == saved.json()
    again = client.post(endpoint, headers=context["headers"], json={"rating": 1})
    assert again.status_code == 409
    assert again.json()["detail"] == "self_assessment_already_recorded"
    events = session_repository.list_events(session_id)
    ratings = [event for event in events if event["event_type"] == "self_assessment_submitted"]
    assert len(ratings) == 1
    assert ratings[0]["payload"] == {"rating": 4, "comment": "synthetic-comment"}
    assert scoring_evidence_projection(ratings) == []
    assert scoring._blind_task_events(ratings) == []


@pytest.mark.parametrize("payload", [
    {}, {"rating": 0}, {"rating": 6}, {"rating": 1.5}, {"rating": True},
    {"rating": 3, "extra": "x"}, {"rating": 3, "comment": "x" * 2501},
])
def test_self_assessment_validation(client, admin_headers, monkeypatch, payload):
    context = _launch_condition_session(client, admin_headers, monkeypatch)
    _set_status(context["session_id"])
    response = client.post(f"/v1/assessment-sessions/{context['session_id']}/self-assessment",
                           headers=context["headers"], json=payload)
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("comment,expected", [(None, None), (" \n ", None), (" " + "x" * 2500 + " ", "x" * 2500)])
def test_self_assessment_comment_boundaries(client, admin_headers, monkeypatch, comment, expected):
    context = _launch_condition_session(client, admin_headers, monkeypatch)
    _set_status(context["session_id"])
    response = client.post(f"/v1/assessment-sessions/{context['session_id']}/self-assessment",
                           headers=context["headers"], json={"rating": 5, "comment": comment})
    assert response.status_code == 201, response.text
    assert response.json()["recorded"]["comment"] == expected


def test_self_assessment_requires_submission(client, admin_headers, monkeypatch):
    context = _launch_condition_session(client, admin_headers, monkeypatch)
    response = client.post(f"/v1/assessment-sessions/{context['session_id']}/self-assessment",
                           headers=context["headers"], json={"rating": 3})
    assert response.status_code == 409
    assert response.json()["detail"] == "session_not_submitted"


def test_self_assessment_refuses_non_assessment_session(client, candidate_headers):
    from helpers import create_frozen_session

    session = create_frozen_session(status="submitted")
    endpoint = f"/v1/assessment-sessions/{session.id}/self-assessment"
    assert client.get(endpoint, headers=candidate_headers).status_code == 404
    assert client.post(endpoint, headers=candidate_headers, json={"rating": 3}).status_code == 404


def test_concurrent_self_assessments_keep_the_first_record(client, admin_headers, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    context = _launch_condition_session(client, admin_headers, monkeypatch)
    _set_status(context["session_id"])
    endpoint = f"/v1/assessment-sessions/{context['session_id']}/self-assessment"
    barrier = Barrier(2)
    append_events = session_repository.append_events

    def append_after_both_reads(*args, **kwargs):
        barrier.wait(timeout=10)
        return append_events(*args, **kwargs)

    monkeypatch.setattr(session_repository, "append_events", append_after_both_reads)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(
            lambda rating: client.post(endpoint, headers=context["headers"], json={"rating": rating}), [2, 5],
        ))
    assert sorted(response.status_code for response in responses) == [201, 409]
    saved = next(response.json() for response in responses if response.status_code == 201)
    refused = next(response.json() for response in responses if response.status_code == 409)
    assert refused["detail"] == "self_assessment_already_recorded"
    assert client.get(endpoint, headers=context["headers"]).json() == saved
    events = session_repository.list_events(UUID(context["session_id"]))
    assert len([event for event in events if event["event_type"] == "self_assessment_submitted"]) == 1


@pytest.mark.parametrize("opened_by", ["debrief", "reflection"])
def test_self_assessment_closed_for_previously_opened_report(client, admin_headers, monkeypatch, opened_by):
    context = _launch_condition_session(client, admin_headers, monkeypatch,
                                        feedback_condition="ai_feedback" if opened_by == "debrief" else "self_reflection")
    _set_status(context["session_id"])
    _score(context["session_id"])
    session_id = UUID(context["session_id"])
    session = session_repository.get_session(session_id)
    if opened_by == "debrief":
        participant = run_records._find_participant_by_session(session_id, tenant_id=session.tenant_id)
        run_records._update_active_participant(UUID(participant["id"]), tenant_id=session.tenant_id,
            expected_session_id=session_id, updates={"debrief_viewed_at": run_common._now()})
    else:
        # Seed a reflection recorded before the rating gate.
        session_repository.append_events(session_id, [{
            "event_type": "self_reflection_submitted", "payload": {"attempt_index": 1, **_answers()},
        }], producer="session_ingest")
    endpoint = f"/v1/assessment-sessions/{session_id}/self-assessment"
    status = client.get(endpoint, headers=context["headers"])
    assert status.status_code == 200, status.text
    assert status.json()["required"] is False
    assert status.json()["recorded"] is None
    response = client.post(endpoint, headers=context["headers"], json={"rating": 3})
    assert response.status_code == 409
    assert response.json()["detail"] == "self_assessment_closed"
    if opened_by == "debrief":
        assert client.get(f"/v1/assessment-sessions/{session_id}/debrief", headers=context["headers"]).status_code == 200
        reflection = client.post(f"/v1/assessment-sessions/{session_id}/self-reflection",
                                 headers=context["headers"], json=_answers())
        assert reflection.status_code == 201, reflection.text


@pytest.mark.parametrize("session_kind,arm", [
    ("task_1", "ai_feedback"),
    ("task_1", "ai_feedback_chat"),
    ("task_2", "ai_feedback"),
    ("task_2", "self_reflection"),
    ("single", "ai_feedback"),
    ("preview", "ai_feedback"),
])
def test_debrief_waits_for_self_assessment_without_side_effects(client, admin_headers, monkeypatch, session_kind, arm):
    if session_kind == "preview":
        family = create_two_attempt_candidate_workspace_family()
        launch = _create_preview(client, admin_headers, {"id": str(family.id)})
        context = {"session_id": launch["session_id"], "headers": _candidate_headers(launch["candidate_id"])}
    else:
        context = _launch_condition_session(client, admin_headers, monkeypatch, feedback_condition=arm,
                                            attempt_keys=["attempt_1"] if session_kind == "single" else None)
    if session_kind == "task_2":
        _set_status(context["session_id"])
        _score(context["session_id"])
        submit_self_assessment(client, context["session_id"], context["headers"])
        first_base = f"/v1/assessment-sessions/{context['session_id']}"
        reflection = client.post(f"{first_base}/self-reflection", headers=context["headers"], json=_answers())
        assert reflection.status_code == 201, reflection.text
        reaction = client.post(f"{first_base}/feedback-reaction", headers=context["headers"], json={"usefulness": "very"})
        assert reaction.status_code == 201, reaction.text
        token = reflection.json()["next_attempt_start_url"].split("token=", 1)[1]
        launch = client.post("/v1/assessment-launch", json={"token": token})
        assert launch.status_code == 201, launch.text
        context = {"session_id": launch.json()["session_id"],
                   "headers": {"Authorization": f"Bearer {launch.json()['access_token']}"}}
    session_id = UUID(context["session_id"])
    base = f"/v1/assessment-sessions/{session_id}"
    _set_status(context["session_id"])
    _score(context["session_id"])
    # The score job serves the steps feedback; the refused debrief read adds no event.
    events = session_repository.list_events(session_id)
    response = client.get(f"{base}/debrief", headers=context["headers"])
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "self_assessment_required"
    session = session_repository.get_session(session_id)
    participant = run_records._find_participant_by_session(session_id, tenant_id=session.tenant_id)
    assert participant.get("debrief_viewed_at") is None
    assert participant.get("launch_metadata", {}).get("next_attempt_start_url") is None
    assert participant.get("launch_metadata", {}).get("next_attempt_participant_id") is None
    assert session_repository.list_events(session_id) == events
    assert client.post(f"{base}/self-assessment", headers=context["headers"], json={"rating": 4}).status_code == 201
    opened = client.get(f"{base}/debrief", headers=context["headers"])
    assert opened.status_code == 200, opened.text
    assert bool(opened.json()["next_attempt_start_url"]) is (session_kind == "task_1")
    assert run_records._find_participant_by_session(session_id, tenant_id=session.tenant_id)["debrief_viewed_at"]


def test_control_reflection_cannot_bypass_required_self_assessment(client, admin_headers, monkeypatch):
    context = _launch_condition_session(client, admin_headers, monkeypatch, improvement_bonus=True)
    _set_status(context["session_id"])
    _score(context["session_id"])
    session_id = UUID(context["session_id"])
    base = f"/v1/assessment-sessions/{session_id}"
    refused = client.post(f"{base}/self-reflection", headers=context["headers"], json=_answers())
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "self_assessment_required"
    assert not any(event["event_type"] == "self_reflection_submitted"
                   for event in session_repository.list_events(session_id))
    before = client.get(f"{base}/self-reflection", headers=context["headers"]).json()
    assert before["self_assessment"]["required"] is True
    assert before["self_assessment"]["recorded"] is None
    assert before["overall_score_out_of_5"] is None
    submit_self_assessment(client, context["session_id"], context["headers"])
    saved = client.post(f"{base}/self-reflection", headers=context["headers"], json=_answers())
    assert saved.status_code == 201, saved.text
    assert saved.json()["recorded"] is True
    assert saved.json()["self_assessment"]["recorded"]["rating"] == 3
    assert saved.json()["overall_score_out_of_5"] is not None


def test_unresolved_attempt_keeps_legacy_status_reads(client, admin_headers, monkeypatch):
    context = _launch_condition_session(client, admin_headers, monkeypatch, feedback_condition="ai_feedback")
    _set_status(context["session_id"])
    _score(context["session_id"])
    session_id = UUID(context["session_id"])
    session = session_repository.get_session(session_id)
    session = session.model_copy(update={"policy": {
        key: value for key, value in session.policy.items() if key not in {"attempt_index", "attempt_role"}
    }})
    session_repository.save_session(session)
    participant = run_records._find_participant_by_session(session_id, tenant_id=session.tenant_id)
    participant, updated = run_records._update_active_participant(
        UUID(participant["id"]), tenant_id=session.tenant_id, expected_session_id=session_id,
        updates={"attempt_index": None, "attempt_role": ""},
    )
    assert updated
    reflection = assessment_runs._self_reflection_status(
        session_id=session_id, participant_payload=participant, session=session,
        events=session_repository.list_events(session_id),
    )
    assert reflection.self_assessment.required is False
    assert reflection.self_assessment.attempt_index == 0
    assert reflection.self_assessment.recorded is None
    base = f"/v1/assessment-sessions/{session_id}"
    debrief = client.get(f"{base}/debrief", headers=context["headers"])
    assert debrief.status_code == 200, debrief.text
    for response in (
        client.get(f"{base}/self-assessment", headers=context["headers"]),
        client.post(f"{base}/self-assessment", headers=context["headers"], json={"rating": 3}),
    ):
        assert response.status_code == 409, response.text
        assert response.json()["detail"] == "self_assessment_not_applicable"
    session_repository.append_events(session_id, [{
        "event_type": "self_assessment_submitted", "payload": {"rating": 4, "comment": None},
    }], producer="session_ingest")
    status = assessment_runs._self_assessment_status(
        participant_payload=participant, session=session, events=session_repository.list_events(session_id),
    )
    assert status.required is False
    assert status.recorded.rating == 4
    assert status.recorded.comment is None


def test_control_score_hidden_until_self_assessment(client, admin_headers, monkeypatch):
    context = _launch_condition_session(client, admin_headers, monkeypatch, improvement_bonus=True)
    _set_status(context["session_id"])
    _score(context["session_id"])
    base = f"/v1/assessment-sessions/{context['session_id']}"
    before = client.get(f"{base}/self-reflection", headers=context["headers"])
    assert before.status_code == 200
    assert before.json()["score_state"] == "ready"
    assert before.json()["overall_score_out_of_5"] is None
    assert before.json()["self_assessment"]["required"] is True
    withheld = client.get(f"{base}/debrief", headers=context["headers"])
    assert withheld.status_code == 409
    assert withheld.json()["detail"] == "feedback_withheld"
    assert client.post(f"{base}/self-assessment", headers=context["headers"], json={"rating": 2}).status_code == 201
    after = client.get(f"{base}/self-reflection", headers=context["headers"]).json()
    assert after["overall_score_out_of_5"] is not None
    assert after["self_assessment"]["required"] is False
