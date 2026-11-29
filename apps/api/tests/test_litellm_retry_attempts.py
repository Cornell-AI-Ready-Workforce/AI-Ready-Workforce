"""Count HTTP attempts through LiteLLM and its installed OpenAI transport."""
import json
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from threading import Event, Lock
from time import monotonic, sleep
from uuid import UUID, uuid4

import pytest
from litellm import (
    APIError, AuthenticationError, BadGatewayError, BadRequestError,
    InternalServerError, NotFoundError, RateLimitError, ServiceUnavailableError, Timeout,
)
from litellm_local_gateway import invoke
from litellm_local_gateway import local_gateway as local_gateway
from litellm_local_gateway import timed_out_gateway as timed_out_gateway

from app.core.config import get_settings
from app.providers.hedged_call import HedgeOutcome, hedged_call
from app.providers.litellm_provider import LiteLLMProvider, _default_completion_fn
from app.providers.llm_call_context import EXCLUDED_SIM_LLM_CALL_CONTEXT, LLMCallAttempt, LLMCallContext, current_llm_call_attempt
from app.providers.model_catalog import SUPPORTED_MODEL_IDS, default_model_for_agent
from app.providers.request_fingerprint import compute_request_fingerprint, normalize_request_params


# Map representative SDK errors; test every budget source with transient failures.
@pytest.mark.parametrize("failure,error,retry_mode,attempts", [
    (failure, error, retry_mode, attempts)
    for failure, error in [
        (None, Timeout), (408, Timeout), (409, APIError), (429, RateLimitError),
        (500, InternalServerError), (502, BadGatewayError),
        (503, ServiceUnavailableError),
        (400, BadRequestError), (401, AuthenticationError),
        (404, NotFoundError),
    ]
    for retry_mode, attempts in [
        ("default", 3), ("setting_zero", 1), ("setting_one", 2), ("caller_zero", 1), ("caller_one", 2), ("ledger_zero", 1),
    ]
    if retry_mode == "default" or failure == 503
])
def test_local_transport_attempt_budget(monkeypatch, local_gateway, caplog, failure, error, retry_mode, attempts):
    url, requests, status, headers = local_gateway
    status[0] = failure
    settings = get_settings()
    monkeypatch.setattr(settings, "litellm_base_url", url)
    monkeypatch.setattr(settings, "litellm_api_key", "sk-test")
    if retry_mode.startswith("setting_"):
        monkeypatch.setattr(settings, "provider_num_retries", 0 if retry_mode == "setting_zero" else 1)
    provider = LiteLLMProvider(
        agent_type="evaluator", available_models=set(SUPPORTED_MODEL_IDS),
        completion_fn=_default_completion_fn, max_retries={"caller_zero": 0, "caller_one": 1}.get(retry_mode),
    )
    overrides = {"max_retries": 0, "num_retries": 0} if retry_mode == "ledger_zero" else {}
    with caplog.at_level("INFO", logger="aiw.llm"), pytest.raises(error):
        invoke(provider, "scoring", request_timeout_seconds=0.3, **overrides)
    retryable = failure is None or failure in {408, 409, 429} or failure >= 500
    assert len(requests) == (attempts if retryable else 1), f"{retry_mode}: {len(requests)} HTTP attempts"
    assert all(request == requests[0] for request in requests)
    assert all(float(header["x-litellm-timeout"]) == 0.3 for header in headers)
    assert all(header["x-litellm-num-retries"] == "0" for header in headers)
    if failure is not None:
        failed = next(json.loads(record.getMessage()) for record in caplog.records
                      if record.name == "aiw.llm" and json.loads(record.getMessage())["event"] == "llm_call_failed")
        assert failed["gateway_attempted_retries"] == 2
        assert failed["gateway_version"] == "local-version"
        if failure == 429:
            assert failed["gateway_rate_limit_type"] == "tokens"
            assert failed["provider_error_type"] == "throttling_error"


@pytest.mark.parametrize("caller", ["workspace_turn", "feedback_chat", "transcription", "segments", "codesign"])
@pytest.mark.parametrize("retries,attempts", [(None, 3)])
def test_other_provider_paths_share_attempt_budget(monkeypatch, timed_out_gateway, caller, retries, attempts):
    url, requests, headers = timed_out_gateway
    settings = get_settings()
    monkeypatch.setattr(settings, "litellm_base_url", url)
    monkeypatch.setattr(settings, "litellm_api_key", "sk-test")
    provider = LiteLLMProvider(
        agent_type="codesign" if caller == "codesign" else "evaluator" if caller == "segments" else "assistant",
        available_models=set(SUPPORTED_MODEL_IDS), completion_fn=_default_completion_fn, max_retries=retries,
    )
    monkeypatch.setattr(provider, "_request_timeout_seconds", 1.0)
    with pytest.raises(Timeout, match="provider_litellm_stream_deadline" if caller == "workspace_turn" else None):
        invoke(provider, caller)
    assert len(requests) == attempts, f"{caller}: {len(requests)} HTTP attempts"
    assert all(request == requests[0] for request in requests)
    assert all(float(header["x-litellm-timeout"]) == 1.0 for header in headers)
    assert all(header["x-litellm-num-retries"] == "0" for header in headers)


@pytest.mark.parametrize("failure,error", [(200, None), (503, ServiceUnavailableError),
                                         (400, BadRequestError), (None, Timeout)],
                         ids=["success", "503-success", "400", "timeout-success"])
def test_retry_logs_and_gateway_attempt_ids(monkeypatch, local_gateway, client, caplog, failure, error):
    url, requests, status, headers = local_gateway
    private_prompt, private_response = uuid4().hex, uuid4().hex
    status[0] = [(200, private_response)] if failure == 200 else [failure, (200, private_response)]
    settings = get_settings()
    monkeypatch.setattr(settings, "litellm_base_url", url)
    monkeypatch.setattr(settings, "litellm_api_key", "sk-test")
    model_id = default_model_for_agent("evaluator")
    gateway_alias = f"test.{model_id}"
    provider = LiteLLMProvider(agent_type="evaluator", available_models={gateway_alias},
                              resolved_models_by_supported={model_id: gateway_alias},
                              completion_fn=_default_completion_fn)
    context = LLMCallContext(tenant_id="tenant_a", purpose="retry_log_test")
    with caplog.at_level("INFO", logger="aiw.llm"):
        if failure == 400:
            with pytest.raises(BadRequestError):
                provider.evaluate_structured(private_prompt, context=context,
                    response_schema={"type": "object", "properties": {}}, request_timeout_seconds=0.3)
        else:
            output = provider.evaluate_structured(private_prompt, context=context,
                response_schema={"type": "object", "properties": {}}, request_timeout_seconds=0.3)
            assert output.content == private_response
            assert output.gateway_call_id == headers[-1]["x-litellm-call-id"]
            assert len(output.gateway_call_id) <= 64

    events = [json.loads(record.getMessage()) for record in caplog.records if record.name == "aiw.llm"]
    attempts = 1 if failure in {200, 400} else 2
    assert len(requests) == attempts
    call_ids = [header["x-litellm-call-id"] for header in headers]
    call_uuid = call_ids[0].rsplit(".", 1)[0]
    UUID(call_uuid)
    assert call_ids == [f"{call_uuid}.{index}" for index in range(1, attempts + 1)]
    trace_ids = {header["x-litellm-trace-id"] for header in headers}
    assert len(trace_ids) == 1
    UUID(next(iter(trace_ids)))
    assert all(float(header["x-litellm-timeout"]) == 0.3 for header in headers)
    assert all(request == requests[0] for request in requests)
    retries = [event for event in events if event["event"] == "llm_call_retry"]
    assert len(retries) == attempts - 1
    assert all(event["model"] == model_id for event in events)
    for retry in retries:
        assert retry["purpose"] == context.purpose
        assert retry["attempt"] == 1
        assert retry["error"] == error.__name__
        assert retry["error_code"] == (408 if failure is None else failure)
        assert isinstance(retry["elapsed_ms"], int) and retry["elapsed_ms"] >= 0
        assert retry["sleep_s"] == 0.5
        assert retry.get("hedge_role") is None
        assert retry["call_id"] == call_ids[0]
        assert retry["trace_id"] in trace_ids
    final = events[-1]
    assert final["event"] == ("llm_call_failed" if failure == 400 else "llm_call_completed")
    assert final["attempts"] == attempts
    assert final["call_id"] == call_ids[-1]
    assert final["trace_id"] in trace_ids
    assert final["gateway_version"] == "local-version"
    assert final["gateway_attempted_retries"] == 2
    if failure != 400:
        assert final["gateway_model_api_base"] == "http://127.0.0.1/upstream"
        assert final["gateway_duration_ms"] == 5
    logged = json.dumps(events)
    assert all(secret not in logged for secret in (private_prompt, private_response, "sk-test", "PRIVATE_HEADER_VALUE"))
    assert all(key not in logged for key in ("messages", "authorization", "x-private-response", "response_text"))


@pytest.mark.parametrize("extra_headers", [None, {"x-existing-extra": "kept-extra", "x-litellm-num-retries": "9"}],
                         ids=["plain", "extra_headers"])
def test_transport_headers_merge_and_preserve_fingerprint(local_gateway, extra_headers):
    url, requests, status, headers = local_gateway
    status[0] = [(200, uuid4().hex)]
    kwargs = dict(model="test", messages=[{"role": "user", "content": "test"}],
                  base_url=url, api_key="sk-test", custom_llm_provider="openai", num_retries=0, timeout=0.3)
    before = compute_request_fingerprint(kwargs)
    if extra_headers is not None:
        kwargs.update(extra_headers=extra_headers, headers={"x-existing-header": "kept-header"})
    assert compute_request_fingerprint(kwargs) == before
    assert "headers" not in normalize_request_params(kwargs)
    assert "extra_headers" not in normalize_request_params(kwargs)
    _default_completion_fn(**kwargs)
    assert len(requests) == 1
    if extra_headers is not None:
        assert headers[0]["x-existing-extra"] == "kept-extra"
        assert headers[0]["x-existing-header"] == "kept-header"
    assert float(headers[0]["x-litellm-timeout"]) == 0.3
    assert headers[0]["x-litellm-num-retries"] == "0"


@pytest.mark.parametrize("winner_role", ["hedge", "primary"])
def test_hedge_winner_stops_loser_transport_retries(monkeypatch, caplog, winner_role):
    import litellm
    import tenacity

    monkeypatch.setattr(tenacity, "wait_exponential", lambda **kwargs: tenacity.wait_fixed(0.01))
    settings = get_settings()
    monkeypatch.setattr(settings, "litellm_base_url", "http://127.0.0.1:1/v1")
    monkeypatch.setattr(settings, "litellm_api_key", "sk-test")
    provider = LiteLLMProvider(agent_type="evaluator", available_models=set(SUPPORTED_MODEL_IDS),
                              completion_fn=_default_completion_fn)
    requests, lock, loser_finished = [], Lock(), Event()
    started = monotonic()

    def transport(**kwargs):
        role = current_llm_call_attempt.get().hedge_role
        with lock:
            count = sum(row[0] == role for row in requests)
            requests.append((role, monotonic(), kwargs))
        if role == winner_role:
            sleep(max(0, started + 0.15 - monotonic()))
            return {"choices": [{"message": {"content": "{}"}}]}
        sleep(0.06 if count == 0 else 0.1)
        raise Timeout(message="test", model="test", llm_provider="openai")

    def call():
        try:
            return HedgeOutcome(value=provider._invoke("test", context=EXCLUDED_SIM_LLM_CALL_CONTEXT,
                response_format={"type": "json_object"}))
        except Timeout as error:
            return HedgeOutcome(error=error)
        finally:
            if current_llm_call_attempt.get().hedge_role != winner_role:
                loser_finished.set()

    monkeypatch.setattr(litellm, "completion", transport)
    with caplog.at_level("INFO", logger="aiw.llm"), ThreadPoolExecutor(max_workers=1) as executor:
        outcome = hedged_call(call, after_seconds=0.02, executor=executor, primary_name="test-primary")
        returned = monotonic()
        assert outcome.error is None and outcome.value.content == "{}"
        assert loser_finished.wait(2)
    loser = "primary" if winner_role == "hedge" else "hedge"
    assert [row[0] for row in requests].count(loser) == 2
    assert [row[0] for row in requests].count(winner_role) == 1
    assert all(when <= returned for role, when, _ in requests if role == loser)
    assert len({kwargs["headers"]["x-litellm-trace-id"] for _, _, kwargs in requests}) == 1
    assert len({kwargs["headers"]["x-litellm-call-id"] for _, _, kwargs in requests}) == len(requests)
    events = [json.loads(record.getMessage()) for record in caplog.records if record.name == "aiw.llm"]
    starts = [event for event in events if event["event"] == "llm_call_started"]
    hedges = [event for event in events if event["event"] == "llm_hedge_started"]
    assert len(starts) == 2 and len(hedges) == 1
    assert {event["trace_id"] for event in starts} == {hedges[0]["trace_id"]}
    assert {event["trace_id"] for event in starts} == {
        kwargs["headers"]["x-litellm-trace-id"] for _, _, kwargs in requests}


def test_hedge_winner_during_backoff_prevents_next_transport_attempt(monkeypatch):
    import litellm
    import tenacity

    primary_backoff = Event()

    def backoff(state):
        primary_backoff.set()
        return 2

    monkeypatch.setattr(tenacity, "wait_exponential", lambda **kwargs: backoff)
    settings = get_settings()
    monkeypatch.setattr(settings, "litellm_base_url", "http://127.0.0.1:1/v1")
    monkeypatch.setattr(settings, "litellm_api_key", "sk-test")
    provider = LiteLLMProvider(agent_type="evaluator", available_models=set(SUPPORTED_MODEL_IDS),
                              completion_fn=_default_completion_fn)
    requests, primary_finished = [], Event()

    def transport(**kwargs):
        role = current_llm_call_attempt.get().hedge_role
        requests.append(role)
        if role == "primary":
            raise Timeout(message="test", model="test", llm_provider="openai")
        assert primary_backoff.wait(2)
        return {"choices": [{"message": {"content": "{}"}}]}

    def call():
        try:
            return HedgeOutcome(value=provider._invoke("test", context=EXCLUDED_SIM_LLM_CALL_CONTEXT,
                response_format={"type": "json_object"}))
        except Timeout as error:
            return HedgeOutcome(error=error)
        finally:
            if current_llm_call_attempt.get().hedge_role == "primary":
                primary_finished.set()

    monkeypatch.setattr(litellm, "completion", transport)
    with ThreadPoolExecutor(max_workers=1) as executor:
        outcome = hedged_call(call, after_seconds=0.02, executor=executor, primary_name="test-primary")
        assert outcome.error is None
        try:
            assert primary_finished.wait(0.5), "loser slept through its two-second backoff after the winner returned"
        finally:
            assert primary_finished.wait(3)
    assert requests == ["primary", "hedge"]


def test_hedge_winner_before_transport_attempt_logs_named_failure(monkeypatch, caplog):
    import litellm

    settings = get_settings()
    monkeypatch.setattr(settings, "litellm_base_url", "http://127.0.0.1:1/v1")
    monkeypatch.setattr(settings, "litellm_api_key", "sk-test")
    monkeypatch.setattr(litellm, "completion", lambda **kwargs: pytest.fail("winner already chosen; no request allowed"))
    provider = LiteLLMProvider(agent_type="evaluator", available_models=set(SUPPORTED_MODEL_IDS),
                              completion_fn=_default_completion_fn)
    winner_event = Event()
    winner_event.set()
    token = current_llm_call_attempt.set(LLMCallAttempt(hedge_role="hedge", winner_event=winner_event))
    try:
        with caplog.at_level("INFO", logger="aiw.llm"), pytest.raises(RuntimeError) as raised:
            provider._invoke("test", context=EXCLUDED_SIM_LLM_CALL_CONTEXT, response_format={"type": "json_object"})
    finally:
        current_llm_call_attempt.reset(token)
    assert type(raised.value).__name__ == "ProviderHedgeWinnerChosen"
    failed = next(json.loads(record.getMessage()) for record in caplog.records
                  if record.name == "aiw.llm" and json.loads(record.getMessage())["event"] == "llm_call_failed")
    assert failed["error"] == "ProviderHedgeWinnerChosen"


def test_queued_hedge_after_winner_sends_no_transport_request(monkeypatch, caplog):
    import litellm

    settings = get_settings()
    monkeypatch.setattr(settings, "litellm_base_url", "http://127.0.0.1:1/v1")
    monkeypatch.setattr(settings, "litellm_api_key", "sk-test")
    provider = LiteLLMProvider(agent_type="evaluator", available_models=set(SUPPORTED_MODEL_IDS),
                              completion_fn=_default_completion_fn)
    queued, release_slot, hedge_finished = Event(), Event(), Event()
    requests = []
    finish = LLMCallAttempt.finish
    caplog.set_level("INFO", logger="aiw.llm")

    def delayed_finish(attempt, *, winner):
        if attempt.hedge_role == "primary":
            assert winner and attempt.winner_event.is_set()
            release_slot.set()
            assert hedge_finished.wait(2), "queued hedge did not start during winner accounting"
        finish(attempt, winner=winner)

    def transport(**kwargs):
        role = current_llm_call_attempt.get().hedge_role
        requests.append(role)
        if role == "primary":
            assert queued.wait(2)
        return {"choices": [{"message": {"content": "{}"}}]}

    def call():
        return HedgeOutcome(value=provider._invoke("test", context=EXCLUDED_SIM_LLM_CALL_CONTEXT,
            response_format={"type": "json_object"}))

    monkeypatch.setattr(LLMCallAttempt, "finish", delayed_finish)
    monkeypatch.setattr(litellm, "completion", transport)
    with ThreadPoolExecutor(max_workers=1) as executor:
        executor.submit(release_slot.wait, 5)
        submit = executor.submit

        def track_submit(*args, **kwargs):
            future = submit(*args, **kwargs)
            future.add_done_callback(lambda _future: hedge_finished.set())
            queued.set()
            return future

        monkeypatch.setattr(executor, "submit", track_submit)
        try:
            outcome = hedged_call(call, after_seconds=0.02, executor=executor, primary_name="test-primary")
            assert outcome.error is None
        finally:
            release_slot.set()
    assert hedge_finished.is_set()
    assert requests == ["primary"]
    hedge_events = [json.loads(record.getMessage()) for record in caplog.records if record.name == "aiw.llm"
                    and json.loads(record.getMessage()).get("hedge_role") == "hedge"]
    assert not any(event["event"] == "llm_call_failed" for event in hedge_events)
    assert [event["event"] for event in hedge_events] == ["llm_hedge_cancelled"]


@pytest.mark.parametrize("cancel", [True, False])
def test_queued_hedge_logs_wait_or_cancellation(caplog, cancel):
    blocked, submitted, release_primary, primary_finished = Event(), Event(), Event(), Event()
    calls = []
    with ThreadPoolExecutor(max_workers=1) as executor:
        executor.submit(blocked.wait)
        submit = executor.submit

        def track_submit(*args, **kwargs):
            future = submit(*args, **kwargs)
            submitted.set()
            return future

        executor.submit = track_submit

        def call():
            role = current_llm_call_attempt.get().hedge_role
            calls.append(role)
            if role == "primary":
                try:
                    assert (submitted if cancel else release_primary).wait(2)
                finally:
                    primary_finished.set()
            return HedgeOutcome(value=role)

        with caplog.at_level("INFO", logger="aiw.llm"), ThreadPoolExecutor(max_workers=1) as caller:
            future = caller.submit(copy_context().run, hedged_call, call,
                                   after_seconds=0.02, executor=executor, primary_name="test-primary")
            try:
                assert submitted.wait(2)
                if not cancel:
                    sleep(0.05)
                    blocked.set()
                assert future.result(timeout=2).value == ("primary" if cancel else "hedge")
            finally:
                blocked.set()
                release_primary.set()
                assert primary_finished.wait(2)
                future.result(timeout=2)
    events = [json.loads(record.getMessage()) for record in caplog.records if record.name == "aiw.llm"]
    assert len(events) == 1
    event = events[0]
    assert event["event"] == ("llm_hedge_cancelled" if cancel else "llm_hedge_started")
    assert event["hedge_role"] == "hedge"
    assert event["queue_wait_ms"] >= (0 if cancel else 40)
    UUID(event["trace_id"])
    assert calls == (["primary"] if cancel else ["primary", "hedge"])
