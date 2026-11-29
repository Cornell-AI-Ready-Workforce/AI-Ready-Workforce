"""Validated judge results survive a retryable card failure without repeating paid calls."""

from copy import deepcopy
import json
import threading

import pytest
from aiw_scoring.engine_runner import Response
from aiw_scoring.engine_api import TransportError
from sqlalchemy import select

from app.repositories.runtime import scoring_repository, session_repository
from app.services import score_job, steps_scoring
from app.services.steps_smoke_transport import card_answer
from app.providers.llm_call_context import JobRuntimeExceeded
from app.db.session import SessionLocal
from app.models.entities import ScoreRunModel
from app.models.judge_checkpoints import StepsJudgeCheckpointModel as Checkpoint
from test_score_results_columns import running_job
from test_steps_score_job import _calls, _served
from test_steps_score_job import steps as steps
from test_steps_score_job_attempts import _set_attempt


def test_retryable_cards_reuse_judges_and_serve_identical_levels(steps, monkeypatch, record_property):
    pair = steps()
    job = running_job(session_repository.get_session(pair["t1"]))
    judged, card_calls, levels = [], [], []
    original_judge = steps.answers["steps_judge"]
    original_cards = steps_scoring._write_cards

    def judge(body):
        judged.append(body)
        return original_judge(body)

    def failed_card(body):
        card_calls.append(body)
        return Response(500)

    def cards(scored, *args, **kwargs):
        levels.append(deepcopy(scored.levels))
        return original_cards(scored, *args, **kwargs)

    steps.answers["steps_judge"] = judge
    steps.answers["steps_cards"] = failed_card
    monkeypatch.setattr(steps_scoring, "_write_cards", cards)
    with pytest.raises(RuntimeError, match="^steps_cards_call_failed:"):
        score_job._handle_score_session(job)
    first_judges, first_cards = len(judged), len(card_calls)
    assert first_judges == 4 and first_cards > 0
    assert _served(pair["t1"]) is None
    first_calls = _calls(pair["t1"])

    def successful_card(body):
        card_calls.append(body)
        return card_answer(body)

    steps.answers["steps_cards"] = successful_card
    score_job._handle_score_session(_set_attempt(job.id, 2))
    assert len(judged) == first_judges
    assert len(card_calls) > first_cards
    assert levels[1] == levels[0]
    assert len([row for row in _calls(pair["t1"]) if row.purpose == "steps_judge"]) == len(first_calls)
    result = scoring_repository.get_report(pair["t1"]).score_result
    assert {dimension: row.level for dimension, row in result.session_record.dimensions.items()} == {
        dimension: row["level"] for dimension, row in levels[0].items()
    }
    assert _served(pair["t1"])[0]["score_run_id"] == str(result.score_run_id)
    record_property("call_counts", json.dumps(dict(first_judges=first_judges, retry_judges=len(judged) - first_judges,
                    first_cards=first_cards, retry_cards=len(card_calls) - first_cards)))


@pytest.mark.parametrize("timeout", ["job", "transport"])
def test_retry_judges_only_the_dimension_missing_after_a_timeout(steps, timeout, record_property):
    pair = steps()
    job = running_job(session_repository.get_session(pair["t1"]))
    judged, cards = [], []
    original = steps.answers["steps_judge"]
    accepted = threading.Barrier(4, timeout=10)
    seen = set()

    def judge(body):
        dimension = json.loads(body)["response_format"]["json_schema"]["name"].removesuffix("_steps")
        judged.append(dimension)
        if dimension not in seen:
            seen.add(dimension)
            accepted.wait()
        if dimension == "diligence":
            if timeout == "job":
                raise JobRuntimeExceeded("job_runtime_exceeded")
            return TransportError("TimeoutError", timeout=True)
        return original(body)

    steps.answers["steps_judge"] = judge
    steps.answers["steps_cards"] = lambda body: cards.append(body) or card_answer(body)
    expected = JobRuntimeExceeded if timeout == "job" else RuntimeError
    with pytest.raises(expected):
        score_job._handle_score_session(job)
    assert set(judged) == {"delegation", "description", "diligence", "discernment"}
    first_calls = len(judged)
    assert cards == []
    with SessionLocal() as db:
        saved = {row.dimension: (deepcopy(row.payload), row.source_score_run_id)
                 for row in db.scalars(select(Checkpoint).where(Checkpoint.job_id == job.id))}
    assert set(saved) == {"description", "delegation", "discernment"}

    def successful_judge(body):
        judged.append(json.loads(body)["response_format"]["json_schema"]["name"].removesuffix("_steps"))
        return original(body)

    steps.answers["steps_judge"] = successful_judge
    score_job._handle_score_session(_set_attempt(job.id, 2))
    assert judged[first_calls:] == ["diligence"]
    assert len(cards) > 0 and _served(pair["t1"]) is not None
    result = scoring_repository.get_report(pair["t1"]).score_result
    with SessionLocal() as db:
        run = db.get(ScoreRunModel, str(result.score_run_id))
        origins = run.judge_checkpoint_provenance["dimensions"]
        from app.services.export_serialization import serialized_row
        assert "judge_checkpoint_provenance" not in serialized_row(run)
        assert list(db.scalars(select(Checkpoint).where(Checkpoint.job_id == job.id))) == []
    for dimension, (cell, source) in saved.items():
        assert result.session_record.dimensions[dimension].level == cell["level"]
        assert origins[dimension]["source_score_run_id"] == source
        assert origins[dimension]["source_job_attempt"] == 1
    assert origins["diligence"]["source_score_run_id"] == str(result.score_run_id)
    assert origins["diligence"]["source_job_attempt"] == 2
    record_property("call_counts", json.dumps(dict(first_judges=first_calls, retry_judges=len(judged) - first_calls,
                    first_cards=0, retry_cards=len(cards), reused_dimensions=len(saved))))
