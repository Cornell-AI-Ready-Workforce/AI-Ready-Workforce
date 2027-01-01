"""Report persistence across writer failures on both job paths."""

import json

import pytest
from aiw_scoring.engine_runner import Response

from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.providers.llm_call_context import JobRuntimeExceeded
from app.repositories.runtime import scoring_repository, session_repository
from app.schemas.contracts import DebriefCardCheck
from app.services import jobs, score_job
from app.services.raw_content_retention import read_feedback_content
from app.services.steps_smoke_transport import card_answer
from test_score_results_columns import running_job
from test_steps_score_job import _served
from test_steps_score_job import steps as steps
from test_steps_score_job_attempts import _set_attempt
from test_transfer_study import _private_job


def _queue_private(pair, first):
    score_job._handle_score_session(first)
    session = session_repository.get_session(pair["t2"])
    session.policy["study_exit"] = True
    session_repository.save_session(session)
    score_job._handle_score_session(running_job(session))
    score = scoring_repository.get_report(session.id).score_result
    job = _private_job(score)
    return session, score, job


def test_old_check_loads_without_failed_dimensions():
    assert DebriefCardCheck.model_validate({"status": "ok"}).failed_dimensions == []


@pytest.mark.parametrize("private", [False, True])
@pytest.mark.parametrize("failure", ["deadline", "call", "checks", "all_checks"])
def test_writer_outcomes_preserve_levels_and_finished_cards(steps, private, failure):
    def answer(body):
        evidence = json.loads(body)["messages"][1]["content"].split("\n## Evidence\n")[1]
        if failure != "all_checks" and json.loads(evidence.rsplit("\n## Task\n", 1)[0])["dimension"] != "description":
            return card_answer(body)
        if failure == "deadline":
            raise JobRuntimeExceeded("job_runtime_exceeded")
        if failure == "call":
            return Response(400)
        return Response(200, b'{"choices":[{"message":{"content":"{}"}}]}')

    steps.answers["steps_cards"] = answer
    pair = steps("self_reflection" if private else "ai_feedback")
    first = running_job(session_repository.get_session(pair["t1"]))
    if private:
        session, score, job = _queue_private(pair, first)
        if failure == "call":
            assert jobs.process_jobs_once()
            retry = _private_job(score)
            assert retry.status == "retrying" and "steps_cards_call_failed" in retry.error_detail
            with SessionLocal.begin() as db:
                queued = db.get(JobRunModel, job.id)
                queued.attempt_count = job.max_attempts - 1
                queued.next_attempt_at = job.created_at
        assert jobs.process_jobs_once()
        assert _private_job(score).status == "completed"
        content = read_feedback_content(tenant_id=job.tenant_id, session_id=str(session.id), instance_id=job.target_id)
    else:
        if failure == "call":
            with pytest.raises(RuntimeError, match="^steps_cards_call_failed:description:"):
                score_job._handle_score_session(first)
            first = _set_attempt(first.id, first.max_attempts)
        score_job._handle_score_session(first)
        content = _served(pair["t1"])[1]
    debrief = content["debrief"]
    sections = debrief["fluency_sections"]
    assert len(sections) == 4 and all(section["score_out_of_5"] for section in sections)
    failed = {section["key"] for section in sections} if failure == "all_checks" else {"description"}
    assert set(debrief["card_check"]["failed_dimensions"]) == failed
    assert (debrief["card_check"]["status"] == "failed") == (failure == "all_checks")
    assert {s["key"] for s in sections if not s["did_well"] and not s["improve"]} == failed


@pytest.mark.parametrize("failure", ["call", "deadline", "checks"])
def test_private_last_attempt_without_a_finished_writer(steps, failure):
    pair = steps("self_reflection")
    first = running_job(session_repository.get_session(pair["t1"]))
    session, score, job = _queue_private(pair, first)
    with SessionLocal.begin() as db:
        db.get(JobRunModel, job.id).attempt_count = job.max_attempts - 1

    def fail(body):
        if failure == "deadline":
            raise JobRuntimeExceeded("job_runtime_exceeded")
        if failure == "call":
            return Response(400)
        return Response(200, b'{"choices":[]}')

    steps.answers["steps_cards"] = fail
    assert jobs.process_jobs_once()
    content = read_feedback_content(tenant_id=job.tenant_id, session_id=str(session.id), instance_id=job.target_id)
    if failure == "checks":
        assert _private_job(score).status == "completed"
        assert content["debrief"]["card_check"]["status"] == "failed"
        assert len(content["debrief"]["card_check"]["failed_dimensions"]) == 4
    else:
        assert _private_job(score).status == "failed_permanent"
        assert content is None
