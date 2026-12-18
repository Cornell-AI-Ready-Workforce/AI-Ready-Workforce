"""Card-stage hedges validate, account, and return without waiting for a loser."""

import json
from concurrent.futures import ThreadPoolExecutor, wait
from contextvars import ContextVar, copy_context
from threading import Event, Lock
from time import monotonic, sleep
from uuid import uuid4

import pytest
from pydantic import BaseModel, ValidationError
from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.db.session import SessionLocal
from app.models.model_calls import LLMCallRecordModel
from app.providers.litellm_provider import LiteLLMProvider
from app.providers.llm_call_context import LLMCallAttempt, LLMCallContext
from app.services import feedback_assistant as feedback
from app.services.feedback_prompts import STEPS_TIP_CHECK_PROMPT
from steps_chat_bundle import LABELS, steps_chat_bundle
from test_feedback_assistant import CONTEXT, ObservedSmoke, tip
from test_score_replay import _record_lookup_score_run


class Output(BaseModel):
    value: int


@pytest.fixture
def call_context(client):
    session_id = uuid4()
    run_id = _record_lookup_score_run(session_id)
    return LLMCallContext(tenant_id="tenant_a", session_id=str(session_id), score_run_id=run_id,
                          purpose="feedback_assistant_tip_check")


def records(context):
    with SessionLocal() as db:
        return db.scalars(select(LLMCallRecordModel).where(LLMCallRecordModel.score_run_id == context.score_run_id)).all()


def call(provider, context, traces, raw_answers):
    return feedback.call_structured(provider, context, "feedback_assistant_tip_check", STEPS_TIP_CHECK_PROMPT,
        {"feedback_labels": LABELS}, Output, feedback.TIP_CHECK_REQUEST, traces, raw_answers=raw_answers)


def response(value):
    return {"choices": [{"message": {"content": json.dumps({"value": value})}}]}


def test_tip_check_hedge_returns_while_primary_and_card_pool_slot_are_occupied(monkeypatch):
    monkeypatch.setattr(feedback, "CARD_HEDGE_AFTER_SECONDS", 0.02, raising=False)
    primary_started, hedge_started, release_primary, primary_finished = Event(), Event(), Event(), Event()
    lock, requests = Lock(), []

    class StalledChecker(ObservedSmoke):
        def evaluate_structured(self, prompt, *, context, **kwargs):
            with lock:
                index = len(requests)
                requests.append((prompt, kwargs))
            if index == 0:
                primary_started.set()
                try:
                    assert release_primary.wait(5)
                finally:
                    primary_finished.set()
            else:
                hedge_started.set()
            return super().evaluate_structured(prompt, context=context, **kwargs)

    provider = StalledChecker()
    item = tip()
    with ThreadPoolExecutor(max_workers=1) as worker_slot:
        future = worker_slot.submit(feedback.check_tips, [item], steps_chat_bundle(), provider, CONTEXT, [])
        try:
            assert primary_started.wait(2)
            assert hedge_started.wait(2), "tip check did not hedge while its primary occupied the card pool"
            assert future.result(timeout=2) == {item.move_id: []}
            assert not primary_finished.is_set(), "losing primary delayed the tip check"
            assert len(requests) == 2 and requests[0] == requests[1]
        finally:
            release_primary.set()
            future.result(timeout=5)
            assert primary_finished.wait(2)


@pytest.mark.parametrize("failure", [None, "timeout", "schema"])
def test_primary_before_threshold_never_starts_hedge(call_context, monkeypatch, failure):
    monkeypatch.setattr(feedback, "CARD_HEDGE_AFTER_SECONDS", 5, raising=False)
    requests, traces, raw_answers = [], [], []
    primary_error = TimeoutError("primary_timeout")

    def completion(**kwargs):
        requests.append(kwargs)
        if failure == "timeout":
            raise primary_error
        return response("invalid" if failure == "schema" else 1)

    provider = LiteLLMProvider(agent_type="evaluator", completion_fn=completion)
    if failure == "timeout":
        with pytest.raises(TimeoutError) as caught:
            call(provider, call_context, traces, raw_answers)
        assert caught.value is primary_error
    elif failure == "schema":
        with pytest.raises(ValidationError):
            call(provider, call_context, traces, raw_answers)
    else:
        assert call(provider, call_context, traces, raw_answers).value == 1
    assert len(requests) == len(traces) == 1
    assert traces[0].failure_code == ("feedback_call_failed" if failure else None)
    assert raw_answers == ([] if failure == "timeout" else [{"value": "invalid" if failure else 1}])
    assert [(row.hedge_role, row.winner) for row in records(call_context)] == (
        [] if failure == "timeout" else [("primary", failure is None)])


@pytest.mark.parametrize("failure", ["timeout", "schema"])
def test_failed_primary_waits_for_running_card_hedge(call_context, monkeypatch, failure):
    monkeypatch.setattr(feedback, "CARD_HEDGE_AFTER_SECONDS", 0.02, raising=False)
    started, release, finished = [Event(), Event()], [Event(), Event()], [Event(), Event()]
    requests, traces, raw_answers, lock = [], [], [], Lock()
    finish = LLMCallAttempt.finish

    def record_finish(attempt, *, winner):
        finish(attempt, winner=winner)
        finished[attempt.hedge_role == "hedge"].set()

    def completion(**kwargs):
        with lock:
            index = len(requests)
            requests.append(kwargs)
        started[index].set()
        assert release[index].wait(5)
        if index == 0 and failure == "timeout":
            raise TimeoutError("primary_timeout")
        return response("invalid" if index == 0 else 2)

    monkeypatch.setattr(LLMCallAttempt, "finish", record_finish)
    provider = LiteLLMProvider(agent_type="evaluator", completion_fn=completion)
    with ThreadPoolExecutor(max_workers=1) as card_pool:
        future = card_pool.submit(call, provider, call_context, traces, raw_answers)
        try:
            assert all(event.wait(2) for event in started), "no card hedge started"
            release[0].set()
            assert finished[0].wait(2)
            assert not wait([future], timeout=0.1).done, "primary failure discarded the running hedge"
            release[1].set()
            assert future.result(timeout=2).value == 2
        finally:
            for event in release:
                event.set()
            assert not wait([future], timeout=5).not_done
            if len(requests) == 2:
                assert all(event.wait(2) for event in finished)
    assert requests[0] == requests[1]
    assert raw_answers == [{"value": 2}]
    assert len(traces) == 2
    assert [trace.failure_code for trace in traces] == ["feedback_call_failed", None]


@pytest.mark.parametrize("first_failure", ["primary", "hedge"])
@pytest.mark.parametrize("primary_failure", ["timeout", "schema"])
def test_both_card_attempts_fail_with_primary_error(call_context, monkeypatch, first_failure, primary_failure):
    monkeypatch.setattr(feedback, "CARD_HEDGE_AFTER_SECONDS", 0.02, raising=False)
    started, release, finished = [Event(), Event()], [Event(), Event()], [Event(), Event()]
    requests, traces, raw_answers, winners, lock = [], [], [], [], Lock()
    primary_error = TimeoutError("primary_timeout")
    finish = LLMCallAttempt.finish

    def record_finish(attempt, *, winner):
        finish(attempt, winner=winner)
        winners.append((attempt.hedge_role, winner))
        finished[attempt.hedge_role == "hedge"].set()

    def completion(**kwargs):
        with lock:
            index = len(requests)
            requests.append(kwargs)
        started[index].set()
        assert release[index].wait(5)
        if index == 0 and primary_failure == "timeout":
            raise primary_error
        return response("primary_invalid" if index == 0 else "hedge_invalid")

    monkeypatch.setattr(LLMCallAttempt, "finish", record_finish)
    provider = LiteLLMProvider(agent_type="evaluator", completion_fn=completion)
    with ThreadPoolExecutor(max_workers=1) as card_pool:
        future = card_pool.submit(call, provider, call_context, traces, raw_answers)
        try:
            assert all(event.wait(2) for event in started), "no card hedge started"
            first = first_failure == "hedge"
            release[first].set()
            assert finished[first].wait(2)
            assert not wait([future], timeout=0.1).done
            release[not first].set()
            with pytest.raises(TimeoutError if primary_failure == "timeout" else ValidationError) as caught:
                future.result(timeout=2)
            if primary_failure == "timeout":
                assert caught.value is primary_error
        finally:
            for event in release:
                event.set()
            assert not wait([future], timeout=5).not_done
    assert raw_answers == ([] if primary_failure == "timeout" else [{"value": "primary_invalid"}])
    assert len(traces) == 2 and all(trace.failure_code == "feedback_call_failed" for trace in traces)
    assert sorted(winners) == [("hedge", False), ("primary", False)]


@pytest.mark.parametrize("stage", ["tip_check", "tip_repair"])
def test_settings_load_failure_surfaces_without_model_answer_failure(monkeypatch, stage):
    with pytest.raises(ValidationError) as invalid_settings:
        Settings(worker_concurrency=0)

    def fail_settings():
        raise invalid_settings.value

    executor = feedback._card_hedge_executor()
    feedback._card_hedge_executor.cache_clear()
    monkeypatch.setattr(feedback, "get_settings", fail_settings)
    provider = ObservedSmoke()
    try:
        with pytest.raises(ValidationError) as caught:
            if stage == "tip_check":
                feedback.check_tips([tip()], steps_chat_bundle(), provider, CONTEXT, [])
            else:
                feedback.validate_and_repair_tips([tip(message='Check "invented words".')],
                    steps_chat_bundle(), provider, CONTEXT, [])
        assert caught.value is invalid_settings.value
        assert provider.calls == []
    finally:
        executor.shutdown()


def test_card_attempts_account_same_fingerprint_and_only_winner_raw_answer(call_context, monkeypatch):
    monkeypatch.setattr(feedback, "CARD_HEDGE_AFTER_SECONDS", 0.02, raising=False)
    marker = ContextVar("card_hedge_context", default=None)
    started, release = [Event(), Event()], [Event(), Event()]
    requests, traces, raw_answers, lock = [], [], [], Lock()

    def completion(**kwargs):
        assert marker.get() == "worker-context"
        with lock:
            index = len(requests)
            requests.append(kwargs)
        started[index].set()
        assert release[index].wait(5)
        return response(index + 1)

    provider = LiteLLMProvider(agent_type="evaluator", completion_fn=completion)
    token = marker.set("worker-context")
    try:
        with ThreadPoolExecutor(max_workers=1) as card_pool:
            future = card_pool.submit(copy_context().run, call, provider, call_context, traces, raw_answers)
            try:
                assert all(event.wait(2) for event in started), "no card hedge started"
                release[1].set()
                assert future.result(timeout=2).value == 2
                assert not release[0].is_set()
                assert len(traces) == 1 and traces[0].failure_code is None
            finally:
                for event in release:
                    event.set()
                assert not wait([future], timeout=5).not_done
                deadline = monotonic() + 3
                while len(records(call_context)) < len(requests) and monotonic() < deadline:
                    sleep(0.01)
    finally:
        marker.reset(token)
    rows = records(call_context)
    assert len(rows) == 2 and len({row.request_fingerprint for row in rows}) == 1
    assert {(row.hedge_role, row.winner) for row in rows} == {("primary", False), ("hedge", True)}
    assert len({row.call_ordinal for row in rows}) == 2
    assert requests[0] == requests[1]
    assert raw_answers == [{"value": 2}], "loser polluted previous_answer"
    assert len(traces) == 1, "late loser changed the caller's returned traces"


def test_card_hedges_start_at_worker_concurrency_ceiling(call_context, monkeypatch):
    monkeypatch.setattr(feedback, "CARD_HEDGE_AFTER_SECONDS", 0.02, raising=False)
    count = get_settings().worker_concurrency * 5
    release_primary, release_hedges, all_hedges = Event(), Event(), Event()
    calls, hedges, lock = {}, 0, Lock()

    def completion(**kwargs):
        nonlocal hedges
        prompt = kwargs["messages"][-1]["content"]
        with lock:
            index = calls.get(prompt, 0)
            calls[prompt] = index + 1
            if index:
                hedges += 1
                if hedges == count:
                    all_hedges.set()
        assert (release_hedges if index else release_primary).wait(5)
        return response(index + 1)

    provider = LiteLLMProvider(agent_type="evaluator", completion_fn=completion)
    with ThreadPoolExecutor(max_workers=count) as card_slots:
        futures = [card_slots.submit(feedback.call_structured, provider, call_context, "feedback_assistant_tip_check",
            STEPS_TIP_CHECK_PROMPT, {"feedback_labels": LABELS, "writer": index}, Output,
            feedback.TIP_CHECK_REQUEST, []) for index in range(count)]
        try:
            assert all_hedges.wait(2), "card hedge queued behind another job's hedge"
            release_hedges.set()
            assert [future.result(timeout=2).value for future in futures] == [2] * count
        finally:
            release_primary.set()
            release_hedges.set()
            assert not wait(futures, timeout=5).not_done
            deadline = monotonic() + 3
            while len(records(call_context)) < count + hedges and monotonic() < deadline:
                sleep(0.01)
            assert len(records(call_context)) == count + hedges
