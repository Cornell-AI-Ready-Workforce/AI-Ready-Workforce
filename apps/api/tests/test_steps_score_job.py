"""The live steps_v1 score job against fake gateways (synthetic data only)."""

from __future__ import annotations

import csv
import io
import json
import threading
from copy import deepcopy
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from aiw_scoring.binding_resolution import shipped_pins
from aiw_scoring.engine_runner import Response, TransportError
from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import issue_access_token
from app.db.session import SessionLocal
from app.models.entities import ScoreRunModel
from app.models.assessments import AssessmentRunModel
from app.models.events import EventLogModel
from app.models.jobs import JobRunModel
from app.models.model_calls import LLMCallRecordModel
from app.models.sessions import SessionModel
from app.models.workspace import CandidateWorkspaceArtifactModel, CandidateWorkspaceArtifactRevisionModel
from app.repositories.runtime import scoring_repository, session_repository
from app.services import assessment_runs, jobs, score_job, steps_scoring
from app.services.assessment_bonus import STEPS_KEYS, STEPS_LEVEL_COLUMNS
from app.services.evaluator_conformance_artifacts import find_score_evaluator_conformance_violations
from app.services.feedback_instances import first_served_feedback
from app.services.job_errors import job_error_code, job_error_detail
from app.services.score_run import get_current_score_run
from app.services.steps_feedback import NO_RISE
from app.services.steps_smoke_transport import card_answer
from app.services.steps_transport import StepsCallRecord
from helpers import create_frozen_session
from test_aiw_scoring_package import StubTransport
from test_score_results_columns import running_job
from test_steps_records import BRIEF, NOW, _participant, _update, _workspace

GIT_SHA, SERVED, PERSON = "3e601a4d0abc0123", "gemini-4-hydrogen-001", "synthetic-steps"
CARD_ROUTE, CARD_SERVED = "nto.gemini-4-hydrogen", "gemini-4-hydrogen"
FLOW = dict(scoring_protocol="steps_v1", scoring_binding=shipped_pins("study1"), primary_source_label="request email",
            deliverable_roles={"plan": "primary", "email": "email"}, deliverable_labels={"plan": "plan", "email": "email"})
SOURCES = ("space_availability.xlsx", "Workplace policy", "Catering guide", "People and availability.xlsx",
           "business_snapshot.xlsx")


class Gateway:
    """The engine Transport of one call site. ``answer`` makes the reply."""

    route = "nto.gemini-4-hydrogen"

    def __init__(self, answer, *, cards=False):
        self.answer, self._records, self._lock = answer, [], threading.Lock()
        self.served = SERVED
        if cards:
            self.route, self.served = CARD_ROUTE, CARD_SERVED

    def sleep(self, _seconds):
        return None

    def records(self):
        with self._lock:
            return tuple(self._records)

    def send(self, body):
        reply = self.answer(body)
        status = getattr(reply, "status", None)
        if status == 200:
            usage = {"prompt_tokens": 10, "completion_tokens": 5}
            reply = Response(200, json.dumps({**json.loads(reply.body), "model": self.served, "usage": usage}).encode())
        now = datetime.now(timezone.utc)
        with self._lock:
            self._records.append(StepsCallRecord(
                call_id=str(uuid4()), nonce=json.loads(body)["metadata"]["nonce"], route=self.route,
                model_served=self.served if status == 200 else None, started_at=now, ended_at=now, timeout_seconds=60.0,
                status=status, transport_error=reply.name if isinstance(reply, TransportError) else None,
                prompt_tokens=10, completion_tokens=5, reasoning_tokens=None,
                dimension=(name.removesuffix("_steps") if (name := json.loads(body)["response_format"]["json_schema"]["name"]).endswith("_steps") else None),
            ))
        return reply


def _sources(db, sid, task):
    for title in ("Dana's email" if task == 1 else "Yusuf's email", *SOURCES):
        artifact_id = str(uuid4())
        db.add(CandidateWorkspaceArtifactModel(artifact_id=artifact_id, tenant_id="tenant_a", session_id=sid,
            artifact_type="text", title=f"sources/{title}", status="source", created_by_actor="system", created_at=NOW))
        db.flush()
        db.add(CandidateWorkspaceArtifactRevisionModel(revision_id=str(uuid4()), tenant_id="tenant_a", session_id=sid,
            artifact_id=artifact_id, revision_number=1, content=f"Synthetic text of {title}.", content_hash="hash",
            metadata_json={}, created_by_actor="system", creation_reason="system_seed", created_at=NOW))


@pytest.fixture
def steps(client, admin_headers, monkeypatch):
    """make(condition) builds a submitted steps_v1 Task 1 and Task 2 of one person in one run.

    make(condition, unit, binding) freezes the scoring unit ``unit`` in both snapshots, with flow_config
    scoring_binding ``binding`` (L536)."""
    monkeypatch.setattr(get_settings(), "git_sha", GIT_SHA)
    answers = {"steps_judge": StubTransport().send, "steps_cards": card_answer}
    monkeypatch.setattr(steps_scoring, "open_steps_transport",
                        lambda *, context: Gateway(answers[context.purpose], cards=context.purpose == "steps_cards"))

    def make(condition="ai_feedback", unit=None, binding=None):
        policy = {"cowork_brief": BRIEF, "raw_content_opt_in": True, "feedback_condition": condition,
                  "improvement_bonus": True}
        base = create_frozen_session(candidate_id=PERSON, status="submitted", policy=policy)
        snapshot = deepcopy(base.instrument_snapshot)
        snapshot["flow_config"].update(FLOW)
        # The pack holds the FLOW slots, as data-pack validation needs: labels name the task's slots (L547).
        snapshot["pack"]["materials"] += [dict(
            id=slot, reference=dict(source_pack_id=snapshot["pack"]["id"], material_id=slot), title=f"{slot}.md",
            content="", metadata=dict(candidate_visible=True, deliverable=slot, path=f"outputs/{slot}.md",
                                      artifact_type="md")) for slot in FLOW["deliverable_roles"]]
        if unit is not None:
            snapshot["scoring_unit"], snapshot["flow_config"]["scoring_binding"] = unit, binding
        t1 = base.model_copy(update={"id": uuid4(), "instrument_snapshot": snapshot})
        t2 = t1.model_copy(update={"id": uuid4(), "policy": {**policy, "source_session_id": str(t1.id)}})
        for session in (t1, t2):
            session_repository.save_session(session)
        response = client.post("/v1/assessment-runs", headers=admin_headers,
                               json={"title": "S11 pair", "task_family_id": str(base.task_family_id),
                                     "policy": {"condition_assignment": "fixed", "feedback_condition": "ai_feedback"}})
        assert response.status_code == 201, response.text
        run, group = response.json()["id"], str(uuid4())
        with SessionLocal.begin() as db:
            # This fixture builds two sessions directly; keep the run's task count aligned with that pair.
            db.get(AssessmentRunModel, run).attempt_keys = ['attempt_1', 'attempt_2']
            for index, session in ((1, t1), (2, t2)):
                _participant(db, run, str(base.task_family_id), str(session.id), group, index)
                _workspace(db, str(session.id), "Draft the plan for the offsite.", "Book the hall.")
                _sources(db, str(session.id), index)
                # A live stream holds positions 1..n; the lab-parity helper writes 0..6 and 600.
                rows = db.query(EventLogModel).filter(EventLogModel.session_id == str(session.id))
                for position, event in reversed(list(enumerate(rows.order_by(EventLogModel.stream_position), 1))):
                    event.stream_position = position
                    db.flush()
        return {"run": run, "t1": t1.id, "t2": t2.id}

    make.answers = answers
    return make


def _calls(sid):
    with SessionLocal() as db:
        return db.scalars(select(LLMCallRecordModel).where(LLMCallRecordModel.session_id == str(sid))).all()


def _served(sid):
    return first_served_feedback(tenant_id="tenant_a", session_id=sid)


def _debrief(sid):
    """The debrief after the required self-rating (L308)."""
    who = dict(session_id=sid, tenant_id="tenant_a", candidate_id=PERSON)
    assessment_runs.record_self_assessment(**who, rating=3, comment=None)
    return assessment_runs.get_assessment_debrief(**who)


def test_task1_job_serves_levels_and_cards_pinned_to_its_run(steps):
    pair = steps()
    job = running_job(session_repository.get_session(pair["t1"]))
    score_job._handle_score_session(job)
    assert session_repository.get_session(pair["t1"]).status == "scored"
    current = get_current_score_run(tenant_id="tenant_a", session_id=str(pair["t1"]))
    score = scoring_repository.get_report(pair["t1"]).score_result
    assert (current["job_id"], current["scorer_version"], current["rubric_version"]) == (job.id, GIT_SHA[:12], "recovery_day_v1")
    assert score.scoring_protocol == "steps_v1" and str(score.score_run_id) == current["id"]
    assert score.scorer_version == score.session_record.pins.engine_sha == GIT_SHA[:12]
    assert find_score_evaluator_conformance_violations(tenant_id="tenant_a") == []
    payload, content = _served(pair["t1"])
    assert payload["score_run_id"] == current["id"] and payload["feedback_condition"] == "ai_feedback"
    debrief = content["debrief"]
    assert debrief["card_check"] == {"status": "ok"} and debrief["adaptive_flexibility_v3"] is None
    assert [section["key"] for section in debrief["fluency_sections"]] == list(STEPS_KEYS)
    assert debrief["bonus_reminder_variant"] == "improve"
    calls = _calls(pair["t1"])
    assert {row.purpose for row in calls} == {"steps_judge", "steps_cards"}
    assert {row.model_id_called for row in calls} == {"nto.gemini-4-hydrogen"}
    assert {row.dimension for row in calls} == set(STEPS_KEYS)
    for row in calls:
        served = SERVED if row.purpose == "steps_judge" else CARD_SERVED
        assert (row.raw_response_body, row.model_id_served, row.score_run_id) == ("", served, current["id"])
        assert "certainty" not in json.dumps(row.request_params) and "confidence" not in json.dumps(row.request_params)
    shown = _debrief(pair["t1"])
    assert shown.scoring_protocol == "steps_v1" and shown.feedback_instance_id == UUID(payload["instance_id"])
    assert shown.overall_score_out_of_5 == debrief["overall_score_out_of_5"]
    # A later attempt of the finished job serves nothing new and makes no call.
    score_job._handle_score_session(job)
    assert len(_calls(pair["t1"])) == len(calls) and _served(pair["t1"])[0] == payload


def test_a_single_attempt_job_scores_and_serves_a_task1(steps):
    # L538: a single-attempt participant stores no attempt index or group; the job scores it as Task 1.
    pair = steps()
    _update(str(pair["t1"]), attempt_group_id=None, attempt_index=None, attempt_role="single")
    score_job._handle_score_session(running_job(session_repository.get_session(pair["t1"])))
    assert session_repository.get_session(pair["t1"]).status == "scored"
    payload, content = _served(pair["t1"])
    assert content["debrief"]["adaptive_flexibility_v3"] is None
    assert _debrief(pair["t1"]).feedback_instance_id == UUID(payload["instance_id"])


def test_a_live_run_stores_the_recovery_day_v1_label(steps):
    """L536: the run row, the result, its record and each model call name recovery_day_v1."""
    pair = steps()
    score_job._handle_score_session(running_job(session_repository.get_session(pair["t1"])))
    current = get_current_score_run(tenant_id="tenant_a", session_id=str(pair["t1"]))
    score = scoring_repository.get_report(pair["t1"]).score_result
    assert current["rubric_version"] == score.rubric_version == score.session_record.version_label == "recovery_day_v1"
    assert {row.rubric_version for row in _calls(pair["t1"])} == {"recovery_day_v1"}


def test_task2_job_reads_the_served_task1_cards_and_shows_the_change(steps, client):
    pair = steps()
    score_job._handle_score_session(running_job(session_repository.get_session(pair["t1"])))
    score_job._handle_score_session(running_job(session_repository.get_session(pair["t2"])))
    debrief = _served(pair["t2"])[1]["debrief"]
    # The fake judge answers both tasks alike, so no level rose.
    assert debrief["adaptive_flexibility_v3"]["af_line"] == NO_RISE and debrief["bonus_reminder_variant"] is None
    assert debrief["adaptive_flexibility_v3"]["steps"] == []
    assert all(section["prior_attempt_score"] is not None for section in debrief["fluency_sections"])
    assert debrief["top_tip"] is None
    shown = _debrief(pair["t2"])
    assert shown.adaptive_flexibility_v3.af_line == NO_RISE and shown.bonus_reminder_variant is None
    assert shown.adaptive_flexibility_v3.steps == []
    # With no new step, the response still sends steps_line, as null (L533).
    token = issue_access_token(role="candidate", user_id=PERSON, tenant_id="tenant_a").access_token
    response = client.get(f"/v1/assessment-sessions/{pair['t2']}/debrief", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200, response.text
    card = response.json()["adaptive_flexibility_v3"]
    assert card["steps"] == [] and "steps_line" in card and card["steps_line"] is None
    rows = list(csv.DictReader(io.StringIO(
        assessment_runs.assessment_run_export_csv(run_id=UUID(pair["run"]), tenant_id="tenant_a"))))
    levels = scoring_repository.get_report(pair["t1"]).score_result.session_record.dimensions
    for row in rows:
        assert row["scoring_protocol"] == "steps_v1" and row["bonus_status"] == "not_improved"
        assert (row["task1_overall_shown"], row["task2_overall_shown"]) == ("", "")
        assert [row[column] for column in STEPS_LEVEL_COLUMNS] == [str(levels[key].level) for key in STEPS_KEYS] * 2


def test_a_failed_card_check_serves_the_levels_with_card_check_failed(steps, caplog):
    empty = json.dumps({"card": {"did_well": [], "next_step": None}, "review_conflicts": []})
    steps.answers["steps_cards"] = lambda _body: Response(
        200, json.dumps({"choices": [{"message": {"content": empty}}]}).encode())
    pair = steps()
    score_job._handle_score_session(running_job(session_repository.get_session(pair["t1"])))
    debrief = _served(pair["t1"])[1]["debrief"]
    assert debrief["card_check"] == {"status": "failed"} and debrief["top_tip"] is None
    assert all(not section["did_well"] and not section["improve"] for section in debrief["fluency_sections"])
    assert "error_code=cards_check_failed" in caplog.text


def test_a_self_reflection_task1_serves_nothing_and_its_task2_masks_no_report(steps):
    pair = steps("self_reflection")
    score_job._handle_score_session(running_job(session_repository.get_session(pair["t1"])))
    assert session_repository.get_session(pair["t1"]).status == "scored" and _served(pair["t1"]) is None
    assert {row.purpose for row in _calls(pair["t1"])} == {"steps_judge"}
    score_job._handle_score_session(running_job(session_repository.get_session(pair["t2"])))
    assert _served(pair["t2"])[1]["debrief"]["adaptive_flexibility_v3"]["af_line"] == NO_RISE


def test_a_task2_before_its_served_task1_fails_and_is_retried(steps):
    pair = steps()
    with pytest.raises(RuntimeError) as raised:
        score_job._handle_score_session(running_job(session_repository.get_session(pair["t2"])))
    assert job_error_code(raised.value) == "steps_task1_report_missing"
    code = jobs._classify_error(raised.value)
    assert jobs._is_permanent_job_error("score", code, job_error_detail(raised.value)) is False
    assert session_repository.get_session(pair["t2"]).status == "submitted" and _calls(pair["t2"]) == []


@pytest.mark.parametrize(("prior", "code"), [
    (lambda record: None, "steps_prior_record_required"),
    (lambda record: record.model_copy(update={"pins": record.pins.model_copy(update={"rubric_sha256": "0" * 64})}),
     "steps_task1_rubric_mismatch"),
])
def test_a_task2_without_a_steps_task1_record_of_its_rubric_is_refused_before_any_call(steps, monkeypatch, prior, code):
    pair = steps()
    score_job._handle_score_session(running_job(session_repository.get_session(pair["t1"])))
    read = assessment_runs._steps_prior_record
    monkeypatch.setattr(assessment_runs, "_steps_prior_record", lambda session: prior(read(session)))
    with pytest.raises(ValueError) as raised:
        score_job._handle_score_session(running_job(session_repository.get_session(pair["t2"])))
    assert job_error_code(raised.value) == code and _calls(pair["t2"]) == []


def test_a_task2_whose_source_session_is_not_its_attempt_group_task1_is_refused_before_any_call(steps):
    pair = steps()
    score_job._handle_score_session(running_job(session_repository.get_session(pair["t1"])))
    with SessionLocal.begin() as db:
        row = db.get(SessionModel, str(pair["t2"]))
        row.policy = {**row.policy, "source_session_id": str(uuid4())}
    with pytest.raises(ValueError) as raised:
        score_job._handle_score_session(running_job(session_repository.get_session(pair["t2"])))
    assert job_error_code(raised.value) == "steps_task1_session_mismatch" and _calls(pair["t2"]) == []


@pytest.mark.parametrize("new_build", [False, True], ids=["route-only", "route-and-build"])
def test_unserved_argon_result_is_rescored_and_served_on_hydrogen_after_roll(steps, monkeypatch, caplog, new_build):
    class WorkerStopped(BaseException):
        pass

    def stop(*_args, **_kwargs):
        raise WorkerStopped()

    session_id = steps()["t1"]
    job = running_job(session_repository.get_session(session_id))
    with monkeypatch.context() as patch:
        patch.setattr(Gateway, "route", "nto.gemini-4-argon")
        patch.setitem(globals(), "SERVED", "gemini-4-argon")
        patch.setattr(steps_scoring, "serve_steps_feedback", stop)
        with pytest.raises(WorkerStopped):
            score_job._handle_score_session(job)
    assert session_repository.get_session(session_id).status == "submitted" and _served(session_id) is None
    first = scoring_repository.get_report(session_id).score_result
    assert first.model_id == first.session_record.pins.model_route == "nto.gemini-4-argon"

    if new_build:
        monkeypatch.setattr(get_settings(), "git_sha", "a" * 12)
    with SessionLocal() as db:
        db.get(JobRunModel, job.id).attempt_count = job.attempt_count = 2
        db.commit()
    score_job._handle_score_session(job)

    assert "steps_checkpoint_binding_mismatch" in caplog.text
    result = scoring_repository.get_report(session_id).score_result
    assert result.model_id == result.session_record.pins.model_route == "nto.gemini-4-hydrogen"
    assert result.scorer_version == ("a" * 12 if new_build else first.scorer_version)
    assert result.score_run_id != first.score_run_id
    payload, content = _served(session_id)
    assert payload["score_run_id"] == str(result.score_run_id)
    assert content["debrief"]["card_check"] == {"status": "ok"}
    assert session_repository.get_session(session_id).status == "scored"
    judges = [row for row in _calls(session_id) if row.purpose == "steps_judge"]
    assert sorted(row.model_id_called for row in judges) == ["nto.gemini-4-argon"] * 4 + ["nto.gemini-4-hydrogen"] * 4
    with SessionLocal() as db:
        runs = db.scalars(select(ScoreRunModel).where(ScoreRunModel.session_id == str(session_id))).all()
    assert sorted((run.job_id == job.id, run.is_current) for run in runs) == [(True, False), (True, True)]


@pytest.mark.parametrize("arm", ["self_reflection", "ai_feedback_chat"])
def test_transfer_study_task_two_scores_without_writing_or_serving_feedback(steps, client, arm):
    pair = steps(arm)
    score_job._handle_score_session(running_job(session_repository.get_session(pair["t1"])))
    assert (_served(pair["t1"]) is not None) == (arm == "ai_feedback_chat")
    session = session_repository.get_session(pair["t2"])
    session.policy["study_exit"] = True
    session_repository.save_session(session)
    job = running_job(session)
    score_job._handle_score_session(job)
    assert {row.purpose for row in _calls(session.id)} == {"steps_judge"}
    assert _served(session.id) is None
    completed = session_repository.get_session(session.id)
    assert completed.status == "scored"
    assert steps_scoring.resumed_steps_report(job, completed, attempt_index=2) is not None
    token = issue_access_token(role="candidate", user_id=PERSON, tenant_id="tenant_a").access_token
    response = client.get(f"/v1/assessment-sessions/{session.id}/debrief", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 409 and response.json()["detail"] == "study_exit"
    rows = list(csv.DictReader(io.StringIO(
        assessment_runs.assessment_run_export_csv(run_id=UUID(pair["run"]), tenant_id="tenant_a"))))
    assert len(rows) == 2
    assert all(row["bonus_status"] == "not_improved" and all(row[col] for col in STEPS_LEVEL_COLUMNS) for row in rows)
