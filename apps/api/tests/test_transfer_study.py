"""Two-arm panel study with a private report and a score-only exit."""
import csv
import io
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest

from app.core.config import get_settings
from app.core.security import issue_access_token
from app.db.session import SessionLocal
from app.models.sessions import SessionModel
from app.models.jobs import JobRunModel
from app.services import jobs
from app.repositories.runtime import scoring_repository, session_repository
from app.services import assessment_runs, score_job, steps_scoring
from app.services.assessment_bonus import STEPS_LEVEL_COLUMNS
from app.repositories.store import store
from app.services import assessment_runs_assignment as assignment
from app.services.assessment_runs_attempts import _ensure_next_assessment_attempt
from app.services.org_directory import ensure_organization
from submission_fixtures import persist_assessment_submission
from test_score_results_columns import running_job
from test_steps_score_job import PERSON, _calls, _served
from test_steps_score_job import steps as steps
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
    assert result.json()["score_state"] == "pending" and "overall_score_out_of_5" not in result.json()
    with monkeypatch.context() as failed:
        failed.setattr("app.services.assessment_runs._latest_score_job_for_session",
                       lambda **_: {"status": "failed_permanent"})
        unavailable = client.get(rating, headers=headers).json()
        assert unavailable == {**result.json(), "score_state": "failed"}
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


@pytest.mark.parametrize("arm", ["self_reflection", "ai_feedback_chat"])
def test_transfer_study_task_two_keeps_cards_private_and_releases_only_overall(steps, client, arm, monkeypatch):
    from app.services.raw_content_retention import read_feedback_content

    monkeypatch.setattr(assessment_runs, "transfer_study_redirect", lambda *_: "https://survey.example.test/return")
    pair = steps(arm)
    score_job._handle_score_session(running_job(session_repository.get_session(pair["t1"])))
    assert (_served(pair["t1"]) is not None) == (arm == "ai_feedback_chat")
    session = session_repository.get_session(pair["t2"])
    session.policy["study_exit"] = True
    session_repository.save_session(session)
    job = running_job(session)
    score_job._handle_score_session(job)
    assert {row.purpose for row in _calls(session.id)} == {"steps_judge"}
    score = scoring_repository.get_report(session.id).score_result
    assert read_feedback_content(tenant_id="tenant_a", session_id=str(session.id), instance_id=str(score.score_run_id)) is None
    assert _served(session.id) is None
    completed = session_repository.get_session(session.id)
    assert completed.status == "scored"
    assert steps_scoring.resumed_steps_report(job, completed, attempt_index=2) is not None
    token = issue_access_token(role="candidate", user_id=PERSON, tenant_id="tenant_a").access_token
    response = client.get(f"/v1/assessment-sessions/{session.id}/debrief", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 409 and response.json()["detail"] == "study_exit"
    headers = {"Authorization": f"Bearer {token}"}
    rating = f"/v1/assessment-sessions/{session.id}/self-assessment"
    before = client.get(rating, headers=headers).json()
    assert before["required"] and "overall_score_out_of_5" not in before and "score_state" not in before
    saved = client.post(rating, headers=headers, json={"rating": 5}).json()
    assert set(saved) == set(before) | {"score_state", "overall_score_out_of_5", "completion_redirect_url"}
    assert saved["score_state"] == "ready"
    private = _private_job(score)
    assert client.get(f"/v1/jobs/{private.id}", headers=headers).status_code == 404
    before_calls = {row.id for row in _calls(session.id)}
    assert jobs.process_jobs_once()
    assert _private_job(score).status == "completed"
    after = [row for row in _calls(session.id) if row.id not in before_calls]
    assert len(after) == 4 and all(row.purpose == "steps_cards" and row.score_run_id == str(score.score_run_id)
                                   for row in after)
    assert {row.purpose for row in _calls(session.id)} == {"steps_judge", "steps_cards"}
    assert _served(session.id) is None
    content = read_feedback_content(tenant_id="tenant_a", session_id=str(session.id), instance_id=str(score.score_run_id))
    assert content["debrief"]["card_check"] == {"status": "ok"}
    assert len(content["debrief"]["fluency_sections"]) == 4
    assert saved["overall_score_out_of_5"] == content["debrief"]["overall_score_out_of_5"]
    assert client.get(rating, headers=headers).json() == saved
    assert client.get(f"/v1/assessment-sessions/{session.id}/debrief", headers=headers).status_code == 409
    rows = list(csv.DictReader(io.StringIO(
        assessment_runs.assessment_run_export_csv(run_id=UUID(pair["run"]), tenant_id="tenant_a"))))
    assert len(rows) == 2
    assert all(row["bonus_status"] == "not_improved" and all(row[col] for col in STEPS_LEVEL_COLUMNS) for row in rows)


def _private_job(score):
    with SessionLocal() as db:
        return db.query(JobRunModel).filter_by(tenant_id="tenant_a", job_type="private_feedback",
                                               target_id=str(score.score_run_id)).one()


def test_private_writer_failure_cannot_roll_back_score(steps, monkeypatch):
    from app.repositories import feedback_content

    pair = steps("self_reflection")
    score_job._handle_score_session(running_job(session_repository.get_session(pair["t1"])))
    session = session_repository.get_session(pair["t2"])
    session.policy["study_exit"] = True
    session_repository.save_session(session)
    retain = feedback_content.retain_feedback_content

    def interrupt(db, **kwargs):
        assert retain(db, **kwargs)
        db.flush()
        raise RuntimeError("private_feedback_interrupted")

    score_job._handle_score_session(running_job(session))
    saved = scoring_repository.get_report(session.id).score_result
    monkeypatch.setattr(feedback_content, "retain_feedback_content", interrupt)
    assert jobs.process_jobs_once()
    queued = _private_job(saved)
    assert queued.status == "retrying"
    assert scoring_repository.get_report(session.id).score_result == saved
    assert _served(session.id) is None
    with SessionLocal() as db:
        assert not db.get(SessionModel, str(session.id)).feedback_instance_content
    monkeypatch.setattr(feedback_content, "retain_feedback_content", retain)
    with SessionLocal.begin() as db:
        db.get(JobRunModel, queued.id).next_attempt_at = queued.created_at
    assert jobs.process_jobs_once()
    assert _private_job(saved).status == "completed"
    assert len([r for r in _calls(session.id) if r.purpose == "steps_judge"]) == 4
    assert scoring_repository.get_report(session.id).score_result == saved


@pytest.mark.parametrize("block", ["purge", "consent", "tenant", "stale"])
def test_private_cards_require_retained_evidence_and_owned_job(steps, block):
    from datetime import UTC, datetime
    from app.models.judge_checkpoints import StepsJudgeCheckpointModel as Checkpoint
    from app.services import private_feedback

    pair = steps("self_reflection")
    score_job._handle_score_session(running_job(session_repository.get_session(pair["t1"])))
    session = session_repository.get_session(pair["t2"])
    session.policy["study_exit"] = True
    if block == "consent":
        session.policy["raw_content_opt_in"] = False
    session_repository.save_session(session)
    score_job._handle_score_session(running_job(session))
    saved = scoring_repository.get_report(session.id).score_result
    if block == "consent":
        with SessionLocal() as db:
            assert not db.query(JobRunModel).filter_by(job_type="private_feedback", target_id=str(saved.score_run_id)).count()
    else:
        job = _private_job(saved)
        if block == "purge":
            with SessionLocal.begin() as db:
                db.get(SessionModel, str(session.id)).raw_content_purged_at = datetime.now(UTC)
            assert jobs.process_jobs_once()
            assert _private_job(saved).status == "completed"
            with SessionLocal() as db:
                assert not db.query(Checkpoint).filter_by(job_id=job.id).count()
        elif block == "tenant":
            ensure_organization("tenant_b")
            job.tenant_id = "tenant_b"
            with pytest.raises(ValueError, match="private_feedback_session_invalid"):
                jobs._execute_job_with_principal(job)
        else:
            job.lease_owner = "expired"
            with pytest.raises(RuntimeError, match="job_ownership_lost"):
                private_feedback.write(job)
    assert {row.purpose for row in _calls(session.id)} == {"steps_judge"}
    assert scoring_repository.get_report(session.id).score_result == saved
    assert _served(session.id) is None
