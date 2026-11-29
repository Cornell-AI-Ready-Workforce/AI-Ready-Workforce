"""The live steps_v1 score job across attempts, previews, pins and pricing (synthetic data only)."""

from __future__ import annotations

import pytest
from aiw_scoring.engine_runner import Response
from fastapi import HTTPException

from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel
from app.models.jobs import JobRunModel
from app.models.sessions import SessionModel
from app.providers.llm_call_context import JobOwnershipLost, JobRuntimeExceeded
from app.repositories.runtime import scoring_repository, session_repository
from app.services import assessment_runs, jobs, score_job, steps_binding, steps_scoring
from app.services.job_errors import job_error_code, job_error_detail
from app.services.score_run import get_current_score_run
import test_steps_score_job as base
from test_score_results_columns import running_job
from test_steps_score_job import PERSON, _calls, _served

steps = base.steps  # The pair fixture of test_steps_score_job.


class WorkerStopped(BaseException):
    pass


def _session(sid):
    return session_repository.get_session(sid)


def _reload(job_id):
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        db.expunge(job)
    return job


def _set_attempt(job_id, attempt):
    with SessionLocal() as db:
        db.get(JobRunModel, job_id).attempt_count = attempt
        db.commit()
    return _reload(job_id)


def _pause_serves(monkeypatch):
    """Stop each serve after the score finalize; paused[i]() resumes serve i."""
    real, paused = steps_scoring.serve_steps_feedback, []

    def pause(*args, **kwargs):
        paused.append(lambda: real(*args, **kwargs))
        raise WorkerStopped()

    monkeypatch.setattr(steps_scoring, "serve_steps_feedback", pause)
    return real, paused


@pytest.mark.parametrize("later,code", [
    ("served", "steps_served_run_mismatch"),
    ("finalized", "score_attempt_superseded"),
    ("scoring", "score_attempt_superseded"),
    ("other_job_finalized", "score_attempt_superseded"),
])
def test_a_superseded_attempt_cannot_serve_the_cards_of_its_run(steps, monkeypatch, later, code):
    real, paused = _pause_serves(monkeypatch)
    pair = steps()
    job = running_job(_session(pair["t1"]))
    with pytest.raises(WorkerStopped):
        score_job._handle_score_session(job)
    first = get_current_score_run(tenant_id="tenant_a", session_id=str(pair["t1"]))["id"]
    # Attempt 1 stopped after its finalize. A later attempt is still scoring, or has finalized or served a new run.
    later_job = running_job(_session(pair["t1"])) if later == "other_job_finalized" else _set_attempt(job.id, 2)
    if later == "served":
        monkeypatch.setattr(steps_scoring, "serve_steps_feedback", real)
        score_job._handle_score_session(later_job)
    elif later != "scoring":
        with pytest.raises(WorkerStopped):
            score_job._handle_score_session(later_job)
    # Attempt 1 resumes and tries to serve the cards of its own run.
    with pytest.raises((RuntimeError, ValueError), match=f"^{code}$"):
        paused[0]()
    if later != "served":
        assert _served(pair["t1"]) is None
        monkeypatch.setattr(steps_scoring, "serve_steps_feedback", real)
        if later == "scoring":
            score_job._handle_score_session(later_job)
        else:
            paused[1]()
    current = get_current_score_run(tenant_id="tenant_a", session_id=str(pair["t1"]))["id"]
    assert current != first and _served(pair["t1"])[0]["score_run_id"] == current
    assert str(scoring_repository.get_report(pair["t1"]).score_result.score_run_id) == current


def test_a_void_session_gets_no_served_feedback(steps, monkeypatch):
    _real, paused = _pause_serves(monkeypatch)
    pair = steps()
    with pytest.raises(WorkerStopped):
        score_job._handle_score_session(running_job(_session(pair["t1"])))
    with SessionLocal.begin() as db:
        db.get(SessionModel, str(pair["t1"])).status = "void"
    with pytest.raises(RuntimeError, match="^score_attempt_superseded$"):
        paused[0]()
    assert _served(pair["t1"]) is None


def test_a_failed_card_call_is_retried_until_the_last_attempt(steps):
    steps.answers["steps_cards"] = lambda _body: Response(500)
    pair = steps()
    job = running_job(_session(pair["t1"]))
    with pytest.raises(RuntimeError) as raised:
        score_job._handle_score_session(job)
    assert job_error_code(raised.value) == "steps_cards_call_failed"
    code = jobs._classify_error(raised.value)
    assert jobs._is_permanent_job_error("score", code, job_error_detail(raised.value)) is False
    assert _session(pair["t1"]).status == "submitted" and _served(pair["t1"]) is None
    score_job._handle_score_session(_set_attempt(job.id, job.max_attempts))
    debrief = _served(pair["t1"])[1]["debrief"]
    assert debrief["card_check"] == {"status": "failed"} and debrief["top_tip"] is None
    assert all(not section["did_well"] and not section["improve"] for section in debrief["fluency_sections"])
    # A call whose reply names no model is not recorded.
    assert {row.purpose for row in _calls(pair["t1"])} == {"steps_judge"}


def _deadline(_body):
    raise JobRuntimeExceeded("job_runtime_exceeded")


def test_a_card_call_deadline_is_retried_and_serves_the_levels_on_the_last_attempt(steps):
    steps.answers["steps_cards"] = _deadline
    pair = steps()
    job = running_job(_session(pair["t1"]))
    with pytest.raises(JobRuntimeExceeded) as raised:
        score_job._handle_score_session(job)
    code = jobs._classify_error(raised.value)
    assert code == "job_runtime_exceeded"
    assert jobs._is_permanent_job_error("score", code, job_error_detail(raised.value)) is False
    assert _session(pair["t1"]).status == "submitted" and _served(pair["t1"]) is None
    score_job._handle_score_session(_set_attempt(job.id, job.max_attempts))
    assert _session(pair["t1"]).status == "scored"
    current = get_current_score_run(tenant_id="tenant_a", session_id=str(pair["t1"]))["id"]
    assert str(scoring_repository.get_report(pair["t1"]).score_result.score_run_id) == current
    payload, content = _served(pair["t1"])
    assert payload["score_run_id"] == current and content["debrief"]["card_check"] == {"status": "failed"}
    assert all(not section["did_well"] and not section["improve"] for section in content["debrief"]["fluency_sections"])


def test_a_judge_call_deadline_fails_the_last_attempt_and_serves_nothing(steps):
    steps.answers["steps_judge"] = _deadline
    pair = steps()
    job = running_job(_session(pair["t1"]))
    with pytest.raises(JobRuntimeExceeded):
        score_job._handle_score_session(_set_attempt(job.id, job.max_attempts))
    assert _session(pair["t1"]).status == "submitted" and _served(pair["t1"]) is None


@pytest.mark.parametrize("lost,code", [
    ("on_the_card_call", "job_ownership_lost"),
    ("after_a_card_call_deadline", "score_attempt_superseded"),
])
def test_a_lost_job_on_its_last_attempt_serves_nothing_from_the_card_path(steps, lost, code):
    pair = steps()
    job = running_job(_session(pair["t1"]))
    job = _set_attempt(job.id, job.max_attempts)

    def answer(_body):
        if lost == "on_the_card_call":
            raise JobOwnershipLost(code)
        _set_attempt(job.id, job.max_attempts + 1)  # Another worker reclaimed the job after its lease expired.
        raise JobRuntimeExceeded("job_runtime_exceeded")

    steps.answers["steps_cards"] = answer
    with pytest.raises(RuntimeError, match=f"^{code}$"):
        score_job._handle_score_session(job)
    assert _session(pair["t1"]).status == "submitted" and _served(pair["t1"]) is None


def test_the_debrief_waits_for_the_served_steps_feedback(steps, monkeypatch):
    def stop(*_args, **_kwargs):
        raise WorkerStopped()

    pair = steps()
    monkeypatch.setattr(steps_scoring, "serve_steps_feedback", stop)
    with pytest.raises(WorkerStopped):
        score_job._handle_score_session(running_job(_session(pair["t1"])))
    assert scoring_repository.get_report(pair["t1"]) is not None
    with pytest.raises(HTTPException) as raised:
        assessment_runs.get_assessment_debrief(session_id=pair["t1"], tenant_id="tenant_a", candidate_id=PERSON)
    assert (raised.value.status_code, raised.value.detail) == (409, "Assessment feedback is not ready yet.")


@pytest.mark.parametrize("name", ["binding_sha256", "facts_sha256", "rubric_sha256"])
def test_a_binding_whose_pins_differ_from_the_package_is_refused(steps, monkeypatch, name):
    pins = dict(steps_binding.RECOVERY_DAY_PINS["recovery_day_v1"](), **{name: "0" * 64})
    monkeypatch.setitem(steps_binding.RECOVERY_DAY_PINS, "recovery_day_v1", lambda: pins)
    pair = steps()
    with pytest.raises(ValueError) as raised:
        score_job._handle_score_session(running_job(_session(pair["t1"])))
    assert job_error_code(raised.value) == "steps_version_pins_mismatch" and _calls(pair["t1"]) == []


def test_a_staff_preview_gets_the_full_score_and_cards_outside_the_task2_mask(steps):
    pair = steps()
    preview = str(pair["t1"])
    with SessionLocal.begin() as db:
        db.get(SessionModel, preview).is_preview = True
        row = db.query(AssessmentParticipantModel).filter_by(session_id=preview).one()
        row.is_preview, row.run_id, row.attempt_group_id, row.attempt_index = True, None, None, None
    score_job._handle_score_session(running_job(_session(pair["t1"])))
    assert _session(pair["t1"]).status == "scored"
    score = scoring_repository.get_report(pair["t1"]).score_result
    payload, content = _served(pair["t1"])
    assert score.scoring_protocol == "steps_v1" and payload["score_run_id"] == str(score.score_run_id)
    assert content["debrief"]["card_check"] == {"status": "ok"}
    assert {row.purpose for row in _calls(pair["t1"])} == {"steps_judge", "steps_cards"}
    with pytest.raises(RuntimeError) as raised:
        score_job._handle_score_session(running_job(_session(pair["t2"])))
    assert job_error_code(raised.value) == "steps_task1_session_not_unique" and _calls(pair["t2"]) == []


def test_each_call_is_priced_from_its_tokens_with_the_provider_catalog(steps, monkeypatch):
    monkeypatch.setattr(base, "SERVED", "gemini-4-hydrogen")
    pair = steps()
    score_job._handle_score_session(running_job(_session(pair["t1"])))
    rows = _calls(pair["t1"])
    assert {row.purpose for row in rows} == {"steps_judge", "steps_cards"}
    for row in rows:
        model, price = (("gemini/gemini-4-hydrogen", 0.0000525) if row.purpose == "steps_judge"
                        else ("gemini/gemini-4-argon", 0.00014))
        assert (row.cost_source, row.priced_model_id) == ("litellm_calculated", model)
        assert row.pricing_catalog_version.endswith("+aiw-l280")
        assert float(row.cost_usd) == pytest.approx(price)
