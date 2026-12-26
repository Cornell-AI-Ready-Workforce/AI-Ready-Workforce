"""Task 2 cannot start between the score commit and publication of Task 1 feedback."""

from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.providers import registry
from app.repositories.runtime import scoring_repository, session_repository
from app.schemas.sessions import Session
from app.services import steps_scoring
from app.services.assessment_runs_attempts import task_two_launch_error
from app.services.feedback_instances import first_served_feedback
from app.services.jobs import process_jobs_until_empty
from helpers import submit_self_assessment
from scale_seed_fixture import synthetic_manifest
from scripts import scale_workload as workload
from test_self_reflection import _answers, _launch_condition_session, _record_reaction, _set_status


@pytest.mark.parametrize("condition,bonus,report_ready,expected", [
    ("ai_feedback", False, True, "task1_feedback_pending"),
    ("ai_feedback_chat", False, True, "task1_feedback_pending"),
    ("self_reflection", False, False, None),
    ("self_reflection", True, False, "score_pending"),
    ("self_reflection", True, True, None),
])
def test_task_two_launch_without_served_cards(monkeypatch, condition, bonus, report_ready, expected):
    source = Session.model_construct(id=uuid4(), policy={"improvement_bonus": bonus})
    events = [{"event_type": "self_reflection_submitted"}, {"event_type": "feedback_reaction_submitted"}]
    monkeypatch.setattr(session_repository, "list_events", lambda session_id: events)
    monkeypatch.setattr(scoring_repository, "get_report", lambda session_id: object() if report_ready else None)

    assert task_two_launch_error(source, feedback_condition=condition) == expected


@pytest.mark.postgres
def test_task_two_launch_requires_served_feedback_after_score_commit(client, monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "model_provider", "smoke")
    monkeypatch.setattr(get_settings(), "git_sha", "a" * 40)
    monkeypatch.setattr(registry, "SmokeProvider", registry.SmokeProvider)
    workload.install_provider(0)
    tenant = "scale-0"
    catalog = workload.create_catalog(client, tenant, synthetic_manifest(tmp_path / "pack"))
    row = workload.prepare(client, workload.launch(client, workload.create_participant(client, catalog)))
    workload.submit(client, row)

    def interrupted(*args, **kwargs):
        raise OperationalError("INSERT", None, Exception("synthetic serve failure"))

    monkeypatch.setattr(steps_scoring, "serve_steps_feedback", interrupted)
    process_jobs_until_empty(worker_id="scale-worker")
    workload.self_assessment(client, row)
    path = f"/v1/assessment-sessions/{row['session_id']}"
    assert client.get(path + "/debrief", headers=row["headers"]).status_code == 409
    reflection = workload.request(client, "POST", path + "/self-reflection", expected=201,
                                  headers=row["headers"], json=_answers())
    workload.request(client, "POST", path + "/feedback-reaction", expected=201,
                     headers=row["headers"], json={"usefulness": "very"})
    token = parse_qs(urlsplit(reflection["next_attempt_start_url"]).query)["token"][0]
    assert first_served_feedback(tenant_id=tenant, session_id=UUID(row["session_id"])) is None
    response = client.post("/v1/assessment-launch", json={"token": token})
    assert_launch_refusal(response, "task1_feedback_pending")
    status = workload.request(client, "GET", path + "/self-reflection", headers=row["headers"])
    assert status["next_attempt_session_id"] is None


def assert_launch_refusal(response, code):
    assert response.status_code == 409, response.text
    body = response.json()
    assert body["detail"] == body["error_detail"] == body["error_code"] == code


@pytest.mark.parametrize("code", ["self_reflection_required", "feedback_reaction_required", "score_pending"])
def test_bonus_launch_refusal_identifies_the_missing_step(client, admin_headers, monkeypatch, code):
    context = _launch_condition_session(client, admin_headers, monkeypatch, improvement_bonus=True)
    session_id = context["session_id"]
    headers = context["headers"]
    _set_status(session_id)
    submit_self_assessment(client, session_id, headers)
    path = f"/v1/assessment-sessions/{session_id}/self-reflection"
    reflection = client.get(path, headers=headers)
    assert reflection.status_code == 200, reflection.text
    token = parse_qs(urlsplit(reflection.json()["next_attempt_start_url"]).query)["token"][0]
    if code != "self_reflection_required":
        recorded = client.post(path, headers=headers, json=_answers())
        assert recorded.status_code == 201, recorded.text
    if code == "score_pending":
        _record_reaction(client, context)
        # A reaction requires a report. Simulate the report becoming unavailable at launch.
        monkeypatch.setattr(scoring_repository, "get_report", lambda session_id: None)

    assert_launch_refusal(client.post("/v1/assessment-launch", json={"token": token}), code)
