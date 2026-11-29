from __future__ import annotations

import json

import pytest

from app.core.config import get_settings
from app.providers.litellm_provider import LiteLLMProvider, _default_completion_fn
from app.providers.llm_call_context import EXCLUDED_SIM_LLM_CALL_CONTEXT, LLMCallContext
from app.providers.model_catalog import SUPPORTED_MODEL_IDS

_SCHEMA = {"type": "object", "properties": {}, "additionalProperties": False}


def test_provider_failure_logs_exclude_exception_prose_and_keep_correlation(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    pii_prose = "candidate@example.test SSN 123-45-6789"
    context = LLMCallContext(
        tenant_id="tenant_log_contract",
        purpose="steps_cards",
        session_id="session_log_contract",
        job_id="job_log_contract",
    )
    settings = get_settings()
    monkeypatch.setattr(settings, "litellm_base_url", "https://litellm.local/v1")
    monkeypatch.setattr(settings, "litellm_api_key", "sk-test")

    def fail_completion(**kwargs: object) -> object:
        raise ValueError(pii_prose)

    provider = LiteLLMProvider(
        agent_type="evaluator",
        completion_fn=fail_completion,
        available_models=set(SUPPORTED_MODEL_IDS),
    )

    caplog.set_level("INFO", logger="aiw.llm")
    with pytest.raises(ValueError):
        provider.evaluate_structured("controlled prompt", response_schema=_SCHEMA, context=context)

    payload = next(
        json.loads(record.getMessage())
        for record in caplog.records
        if '"event": "llm_call_failed"' in record.getMessage()
    )
    assert pii_prose not in json.dumps(payload)
    assert payload["provider"] == "litellm"
    assert payload["error"] == "ValueError"
    assert payload["tenant_id"] == "tenant_log_contract"
    assert payload["session_id"] == "session_log_contract"
    assert payload["job_id"] == "job_log_contract"
    assert "prompt_hash" not in payload


@pytest.mark.parametrize("header_value,expected,expected_base,limit_type,error_type,allowed", [
    (" " + "g" * 64 + " ", "g" * 64, "g" * 64, "requests", "throttling_error", True),
    (" gateway-test ", "gateway-test", "gateway-test", "tokens", "rate_limit_error", True),
    (" ", None, None, "max_parallel_requests", "internal_server_error", True),
    ("g" * 65, None, "g" * 65, "PRIVATE_LIMIT", "PRIVATE_TYPE", False),
    (" " + "g" * 128 + " ", None, "g" * 128, "requests", "budget_exceeded", True),
    ("g" * 129, None, None, None, None, False),
    ("gateway\x00PRIVATE", None, None, None, None, False),
    (123, None, None, {"PRIVATE": "limit"}, {"PRIVATE": "type"}, False),
])
def test_provider_logs_validate_gateway_fields(monkeypatch, caplog, header_value, expected, expected_base, limit_type, error_type, allowed):
    from litellm import RateLimitError

    error = RateLimitError(message="PRIVATE_PROMPT", model="test", llm_provider="openai",
                          body={"error": {"message": "PRIVATE_RESPONSE", "type": error_type, "code": "429"}})
    error.litellm_response_headers = {
        "x-litellm-call-id": header_value,
        "x-litellm-version": header_value,
        "x-litellm-model-api-base": header_value,
        "rate_limit_type": limit_type,
    }

    outcomes = [error, error, {
        "choices": [{"message": {"content": "{}"}}],
        "_hidden_params": {"additional_headers": error.litellm_response_headers},
    }]

    def completion(**_kwargs):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    settings = get_settings()
    monkeypatch.setattr(settings, "litellm_base_url", "https://litellm.local/v1")
    monkeypatch.setattr(settings, "litellm_api_key", "sk-test")
    monkeypatch.setattr("litellm.completion", completion)
    monkeypatch.setattr("app.providers.litellm_provider.time.sleep", lambda _seconds: None)
    provider = LiteLLMProvider(agent_type="evaluator", completion_fn=_default_completion_fn,
                              available_models=set(SUPPORTED_MODEL_IDS), max_retries=1)
    with caplog.at_level("INFO", logger="aiw.llm"):
        with pytest.raises(RateLimitError):
            provider.annotate_segments("PRIVATE_PROMPT", context=EXCLUDED_SIM_LLM_CALL_CONTEXT)
        provider.annotate_segments("PRIVATE_PROMPT", context=EXCLUDED_SIM_LLM_CALL_CONTEXT)

    events = [json.loads(record.getMessage()) for record in caplog.records if record.name == "aiw.llm"
              and json.loads(record.getMessage())["event"] != "llm_call_started"]
    assert [row["event"] for row in events] == ["llm_call_retry", "llm_call_failed", "llm_call_completed"]
    for row in events:
        if row["event"] != "llm_call_completed":
            assert row.get("gateway_rate_limit_type") == (limit_type if allowed else None)
            assert row.get("provider_error_type") == (error_type if allowed else None)
        for field in ("gateway_call_id", "gateway_version"):
            assert row.get(field) == expected
        assert row.get("gateway_model_api_base") == expected_base
    assert "PRIVATE" not in caplog.text
