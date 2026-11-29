"""Failed calls retain transport and attempt context without response text."""
import json

import httpx
import pytest
from litellm import ServiceUnavailableError, Timeout

from app.core.config import get_settings
from app.providers.litellm_provider import LiteLLMProvider
from app.providers.llm_call_context import LLMCallAttempt, LLMCallContext, current_llm_call_attempt
from app.providers.model_catalog import SUPPORTED_MODEL_IDS


@pytest.mark.parametrize("failure,code,ledger,gateway_headers,retries", [
    pytest.param(failure, code, ledger, headers, retries, id=f"{header_id}-{ledger}-{failure}-{code}")
    for failure, code in [("timeout", 408), ("503", 503), ("parser", None)]
    for ledger in [False, True]
    for header_id, headers, retries in [("no_headers", None, None)] + [
        (header_id, {
            "x-litellm-version": "gateway-test-version", "x-litellm-attempted-retries": value,
            "x-private-response": "PRIVATE_HEADER_VALUE",
        }, retries)
        for header_id, value, retries in [
            ("response_headers", "2", 2),
        ]
    ]
    if (not ledger and (header_id == "response_headers" or (header_id == "no_headers" and failure == "timeout")))
    or (ledger and header_id == "response_headers" and failure == "503")
])
def test_failed_call_logs_elapsed_transport_and_attempt_context(monkeypatch, caplog, failure, code, ledger, gateway_headers, retries):
    private_text = "PRIVATE_PROMPT_OR_REPLY"
    settings = get_settings()
    monkeypatch.setattr(settings, "litellm_base_url", "http://127.0.0.1:1/v1")
    monkeypatch.setattr(settings, "litellm_api_key", "sk-test")
    errors = {
        "timeout": Timeout(message=private_text, model="test", llm_provider="openai"),
        "503": ServiceUnavailableError(message=private_text, model="test", llm_provider="openai"),
        "parser": RuntimeError(private_text),
    }
    error = errors[failure]
    if gateway_headers and failure != "parser":
        error.litellm_response_headers = httpx.Headers(gateway_headers)

    def completion(**_kwargs):
        if failure != "parser":
            raise error
        return {"choices": [{"message": {"content": private_text}}], "_hidden_params": {
            "additional_headers": {f"llm_provider-{key}": value for key, value in (gateway_headers or {}).items()},
        }}

    def parse(_response):
        raise error

    monkeypatch.setattr("app.db.llm_call_records.record_llm_call", lambda **kwargs: None)
    provider = LiteLLMProvider(
        agent_type="evaluator", available_models=set(SUPPORTED_MODEL_IDS), completion_fn=completion,
    )
    context = LLMCallContext(tenant_id="tenant_a", session_id="test", job_id="job",
                             purpose="deliverables_ledger" if ledger else "description_judge")
    overrides = {"request_timeout_seconds": 480.0, "max_retries": 0, "num_retries": 0} if ledger else {}
    token = current_llm_call_attempt.set(LLMCallAttempt(hedge_role="hedge"))
    try:
        with caplog.at_level("INFO", logger="aiw.llm"), pytest.raises(type(error)):
            provider._invoke(private_text, context=context, response_format={"type": "json_object"},
                             response_parser=parse, **overrides)
    finally:
        current_llm_call_attempt.reset(token)

    events = [json.loads(record.getMessage()) for record in caplog.records if record.name == "aiw.llm"]
    failed = [event for event in events if event["event"] == "llm_call_failed"]
    assert len(failed) == 1
    log = failed[0]
    assert isinstance(log["elapsed_ms"], int) and log["elapsed_ms"] >= 0
    assert log["request_timeout_seconds"] == (480.0 if ledger else 240.0)
    assert log["num_retries"] == (0 if ledger else 2)
    assert log["hedge_role"] == "hedge"
    assert log["job_id"] == "job" and log["purpose"] == context.purpose
    assert log["error"] == type(error).__name__
    if code is None:
        assert "error_code" not in log
    else:
        assert log["error_code"] == code
    if gateway_headers is None:
        assert "gateway_version" not in log
        assert "gateway_attempted_retries" not in log
    else:
        assert log["gateway_version"] == gateway_headers["x-litellm-version"]
        assert log.get("gateway_attempted_retries") == retries
    assert "PRIVATE_HEADER_VALUE" not in json.dumps(events)
    assert private_text not in json.dumps(events)
