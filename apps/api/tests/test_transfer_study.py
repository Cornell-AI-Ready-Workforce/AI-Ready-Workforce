"""Two-arm panel study with a scored but unreported second task."""
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest

from app.core.config import get_settings
from app.core.security import issue_access_token
from app.repositories.runtime import session_repository
from app.repositories.store import store
from app.services import assessment_runs_assignment as assignment
from app.services.assessment_runs_attempts import _ensure_next_assessment_attempt
from app.services.org_directory import ensure_organization
from submission_fixtures import persist_assessment_submission
from test_study_entry import CONNECT_IDS, _complete_task_one_feedback, _create_two_attempt_family


def _run(client, admin_headers, **overrides):
    return client.post("/v1/assessment-runs", headers=admin_headers, json={
        "title": "Transfer study", "task_family_id": str(_create_two_attempt_family().id),
        "panel_study": True, "policy": {"transfer_study_project_id": CONNECT_IDS["project_id"]},
        **overrides,
    })


@pytest.mark.parametrize("override", [
    {"panel_study": False},
    {"attempt_keys": ["attempt_1"]},
    {"policy": {"transfer_study_project_id": CONNECT_IDS["project_id"], "condition_assignment": "fixed"}},
    {"policy": {"transfer_study_project_id": CONNECT_IDS["project_id"], "improvement_bonus": False}},
])
def test_transfer_study_refuses_incompatible_run(client, admin_headers, override):
    assert _run(client, admin_headers, **override).status_code == 409


@pytest.mark.parametrize("arm", ["self_reflection", "ai_feedback_chat"])
def test_transfer_study_round_trip(client, admin_headers, monkeypatch, arm):
    run = _run(client, admin_headers)
    assert run.status_code == 201, run.text
    run_id = run.json()["id"]
    settings = get_settings()
    monkeypatch.setattr(settings, "study_entry_run_id", run_id)
    monkeypatch.setattr(settings, "study_entry_tenant_id", "tenant_a")
    monkeypatch.setattr(settings, "study_completion_redirect_url", "https://survey.example.test/return")
    patch = client.patch(f"/v1/assessment-runs/{run_id}", headers=admin_headers,
                         json={"policy": {"condition_assignment": "fixed"}})
    assert patch.status_code == 409
    entry = "/v1/assessment-study-entry"
    assert client.post(entry, json={**CONNECT_IDS, "project_id": "other"}).status_code == 404
    with monkeypatch.context() as invalid:
        invalid.setattr(settings, "study_completion_redirect_url", None)
        assert client.post(entry, json=CONNECT_IDS).status_code == 503
    assert not list(store.assessment_participants.values())
    started = client.post(entry, json=CONNECT_IDS)
    assert started.status_code == 201
    token = started.json()["start_url"].split("token=")[1]
    draws = []

    def draw(arms):
        draws.append(tuple(arms))
        return arm

    monkeypatch.setattr(assignment.secrets, "choice", draw)
    launch = "/v1/assessment-launch"
    first = client.post(launch, json={"token": token}).json()
    sid = UUID(first["session_id"])
    first_headers = {"Authorization": f"Bearer {first['access_token']}"}
    first_read = client.get(f"/v1/sessions/{sid}", headers=first_headers)
    assert first_read.status_code == 200
    assert "study_exit" not in first_read.json()["policy"]
    assert client.post(launch, json={"token": token}).json()["session_id"] == str(sid)
    source = session_repository.get_session(sid)
    assert source.policy["feedback_condition"] == arm and source.policy["improvement_bonus"]
    session_repository.append_events(sid, [{"event_type": "candidate_preflight_acknowledged", "payload": {}}],
                                     producer="session_lifecycle")
    persist_assessment_submission(sid, tenant_id="tenant_a")
    participant = store.assessment_participants[UUID(first["participant_id"])]
    url, _, _ = _ensure_next_assessment_attempt(participant, session_id=sid, tenant_id="tenant_a")
    _complete_task_one_feedback({"first_session_id": str(sid)})
    second = client.post(launch, json={"token": url.split("token=")[1]})
    assert second.status_code == 201, second.text
    assert draws == [("self_reflection", "ai_feedback_chat")]
    second_id = second.json()["session_id"]
    headers = {"Authorization": f"Bearer {second.json()['access_token']}"}
    second_read = client.get(f"/v1/sessions/{second_id}", headers=headers)
    assert second_read.status_code == 200
    assert second_read.json()["policy"]["study_exit"] is True
    target = session_repository.get_session(UUID(second_id))
    assert target.policy["feedback_condition"] == arm and target.policy["improvement_bonus"]
    session_repository.save_session(target.model_copy(update={"status": "submitted"}))
    persist_assessment_submission(UUID(second_id), tenant_id="tenant_a")
    reopened = client.get(f"/v1/sessions/{second_id}", headers=headers)
    assert reopened.status_code == 200
    assert reopened.json()["policy"]["study_exit"] is True
    base = f"/v1/assessment-sessions/{second_id}"
    rating = f"{base}/self-assessment"
    assert client.get(f"{base}/debrief", headers=headers).json()["detail"] == "study_exit"
    before = client.get(rating, headers=headers).json()
    assert before["study_exit"] and before["required"] and "completion_redirect_url" not in before
    with monkeypatch.context() as invalid:
        invalid.setattr(settings, "study_completion_redirect_url", None)
        assert client.post(rating, headers=headers, json={"rating": 3}).status_code == 503
    assert client.get(rating, headers=headers).json() == before
    result = client.post(rating, headers=headers, json={"rating": 3})
    assert result.status_code == 201, result.text
    returned = urlsplit(result.json()["completion_redirect_url"])
    assert returned.netloc == "survey.example.test"
    assert parse_qs(returned.query) == {
        "participantId": [CONNECT_IDS["participant_id"]], "projectId": [CONNECT_IDS["project_id"]],
        "assignmentId": [CONNECT_IDS["assignment_id"]], "platformSessionId": [second_id],
    }
    assert client.get(rating, headers=headers).json() == result.json()
    ensure_organization("tenant_b")
    other = issue_access_token(role="candidate", user_id=target.candidate_id, tenant_id="tenant_b")
    assert client.get(rating, headers={"Authorization": f"Bearer {other.access_token}"}).status_code == 404
    with monkeypatch.context() as invalid:
        invalid.setattr(settings, "study_completion_redirect_url", "http://survey.example.test")
        assert client.get(rating, headers=headers).status_code == 503
    assert client.get(f"{base}/debrief", headers=headers).json()["detail"] == "study_exit"
    assert client.post(f"{base}/feedback-reaction", headers=headers, json={"usefulness": "very"}).status_code == 409
    assert client.post(launch, json={"token": token}).json()["session_id"] == second_id
