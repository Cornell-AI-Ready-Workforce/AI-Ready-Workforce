"""A single report review on the score job, using only synthetic gateway replies."""

import json

import pytest
from aiw_scoring.engine_api import Response, TransportError
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.judge_checkpoints import StepsJudgeCheckpointModel as Checkpoint
from app.providers.llm_call_context import JobOwnershipLost, JobRuntimeExceeded
from app.repositories.runtime import scoring_repository, session_repository
from app.services import score_job
from app.services.assessment_bonus import STEPS_KEYS
from app.services.steps_smoke_transport import card_answer
from steps_unit import STRONG, WEAK, demo_unit, reference
from test_score_results_columns import running_job
from test_steps_score_job import _calls, _served, steps as steps
from test_steps_score_job_attempts import _set_attempt
from test_steps_unit_session import card_data, named_check


def _review_only(answer):
    def send(body):
        request = json.loads(body)
        schema = request["response_format"]["json_schema"]["name"]
        if schema == "feedback_assistant_cards":
            return card_answer(body)
        assert schema == "feedback_assistant_review" and request["reasoning_effort"] == "medium"
        return answer(body)
    return send


def _assert_levels_only(sid):
    content = _served(sid)[1]
    debrief = content["debrief"]
    assert debrief["card_check"] == {"status": "failed"} and debrief["top_tip"] is None
    sections = debrief["fluency_sections"]
    assert {s["key"] for s in sections} == set(STEPS_KEYS)
    assert all(s["score_out_of_5"] and not s["did_well"] and not s["improve"] for s in sections)


def test_only_reviewed_lines_are_served_and_shared_evidence_keeps_its_marks(steps):
    unit = demo_unit()
    sid = steps("ai_feedback", unit, reference(unit))["t1"]
    steps.answers["steps_judge"] = named_check
    drafts = []

    def review(body):
        cards = card_data(body)["cards"]
        drafts.extend(cards)
        assert all(not c["next_step"] or c["next_step"]["step_id"] not in ("dil_5", "dil_10") for c in cards)
        reply = json.loads(card_answer(body).body)
        message = reply["choices"][0]["message"]
        answer = json.loads(message["content"])
        target, = [item for item in answer["praise"] if item["step_id"] == STRONG]
        target["verdict"] = "unsupported"
        message["content"] = json.dumps(answer)
        return Response(200, json.dumps(reply).encode())

    steps.answers["steps_cards"] = _review_only(review)
    score_job._handle_score_session(running_job(session_repository.get_session(sid)))
    draft, = [c for c in drafts if c["dimension"] == "diligence"]
    assert {line["act_id"] for line in draft["did_well"]} == {"M1"}
    debrief = _served(sid)[1]["debrief"]
    section, = [s for s in debrief["fluency_sections"] if s["key"] == "diligence"]
    assert [line["line_id"] for line in section["did_well"]] == ["dil_9", WEAK]
    assert debrief["card_check"] == {"status": "rewritten"}
    assert "unsupported" not in json.dumps(debrief)
    record = scoring_repository.get_report(sid).score_result.session_record
    marks = record.dimensions["diligence"].item_statuses
    assert marks[STRONG] == marks[WEAK] == marks["dil_9"] == "yes"


def test_incomplete_review_is_charged_but_cannot_serve_unreviewed_cards(steps, caplog):
    sid = steps()["t1"]
    incomplete = json.dumps(dict(praise=[], tips=[], priority=None))
    reply = Response(200, json.dumps({"choices": [{"message": {"content": incomplete}}]}).encode())
    steps.answers["steps_cards"] = _review_only(lambda _: reply)
    score_job._handle_score_session(running_job(session_repository.get_session(sid)))
    _assert_levels_only(sid)
    assert "error_code=cards_check_failed stage=review" in caplog.text
    row, = [call for call in _calls(sid) if call.dimension == "review"]
    assert (row.stage, row.purpose, row.raw_response_body) == ("review", "steps_cards", "")
    assert row.total_tokens == 15 and row.cost_usd > 0


@pytest.mark.parametrize("failure,count,reason", [
    (Response(429), 5, "rate_limited"),
    (TransportError("TimeoutError", timeout=True), 2, "read_timeout"),
    (Response(503), 4, "transport"),
    (Response(403), 1, "authentication_failed"),
])
def test_review_retries_are_bounded_and_only_judges_survive_the_job_retry(steps, failure, count, reason):
    sid = steps()["t1"]
    job = running_job(session_repository.get_session(sid))
    nonces = []

    def fail(body):
        nonces.append(json.loads(body)["metadata"]["nonce"])
        return failure

    steps.answers["steps_cards"] = _review_only(fail)
    with pytest.raises(RuntimeError, match=f"^steps_cards_call_failed:review:{reason}$"):
        score_job._handle_score_session(job)
    assert len(set(nonces)) == len(nonces) == count
    assert _served(sid) is None
    with SessionLocal() as db:
        assert set(db.scalars(select(Checkpoint.dimension).where(Checkpoint.job_id == job.id))) == set(STEPS_KEYS)
    first = _calls(sid)
    assert {row.dimension for row in first if row.purpose == "steps_cards"} == set(STEPS_KEYS)
    steps.answers["steps_judge"] = lambda _: pytest.fail("judged a completed dimension again")
    steps.answers["steps_cards"] = card_answer
    score_job._handle_score_session(_set_attempt(job.id, 2))
    first_ids = {call.id for call in first}
    second = [row for row in _calls(sid) if row.id not in first_ids]
    assert {row.dimension for row in second} == {*STEPS_KEYS, "review"}
    assert len(second) == len(STEPS_KEYS) + 1
    receipt, content = _served(sid)
    assert {row.score_run_id for row in second} == {receipt["score_run_id"]}
    assert content["debrief"]["card_check"] == {"status": "ok"}


@pytest.mark.parametrize("error", [JobRuntimeExceeded, JobOwnershipLost])
def test_last_attempt_never_serves_the_drafts_after_an_interrupted_review(steps, error):
    sid = steps()["t1"]
    job = running_job(session_repository.get_session(sid))

    def interrupt(_):
        raise error("job_ownership_lost" if error is JobOwnershipLost else "job_runtime_exceeded")

    steps.answers["steps_cards"] = _review_only(interrupt)
    last = _set_attempt(job.id, job.max_attempts)
    if error is JobOwnershipLost:
        with pytest.raises(JobOwnershipLost):
            score_job._handle_score_session(last)
        assert _served(sid) is None
    else:
        score_job._handle_score_session(last)
        _assert_levels_only(sid)
