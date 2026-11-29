from __future__ import annotations

from app.core.config import get_settings
from app.providers.litellm_provider import LiteLLMProvider
from app.providers.llm_call_context import EXCLUDED_SIM_LLM_CALL_CONTEXT, LLMCallContext
from app.providers.model_catalog import SUPPORTED_MODEL_IDS
from app.providers.request_fingerprint import compute_request_fingerprint, normalize_request_params


def _base_settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "litellm_base_url", "https://litellm.local/v1")
    monkeypatch.setattr(settings, "litellm_api_key", "sk-test")
    monkeypatch.setattr(settings, "provider_request_timeout_seconds", 45.0)
    return settings


def _spy():
    captured: list[dict] = []

    def _completion(**kwargs):
        captured.append(kwargs)
        return {"choices": [{"message": {"content": "ok"}}]}

    return captured, _completion


def test_max_retries_zero_pins_num_retries_zero_explicitly(monkeypatch):
    """max_retries=0 means the caller (e.g. the durable job queue) owns retries:
    one claimed attempt must issue at most one HTTP request. num_retries must be
    sent as 0 explicitly — omitting it lets litellm's OpenAI handler restore its
    own default of 2."""
    _base_settings(monkeypatch)
    captured, completion = _spy()
    provider = LiteLLMProvider(
        agent_type="codesign",
        max_retries=0,
        completion_fn=completion,
        available_models=set(SUPPORTED_MODEL_IDS),
    )
    provider._invoke("prompt", context=EXCLUDED_SIM_LLM_CALL_CONTEXT)
    assert captured[0]["num_retries"] == 0


def test_ledger_transport_overrides_are_local_and_preserve_fingerprint(monkeypatch):
    from app.db import llm_call_records

    settings = _base_settings(monkeypatch)
    monkeypatch.setattr(settings, "provider_request_timeout_seconds", 240.0)
    monkeypatch.setattr(settings, "provider_num_retries", 2)
    monkeypatch.setattr(llm_call_records, "record_llm_call", lambda **kwargs: None)
    captured, completion = _spy()
    provider = LiteLLMProvider(
        agent_type="evaluator", completion_fn=completion, available_models=set(SUPPORTED_MODEL_IDS)
    )
    context = LLMCallContext(tenant_id="tenant_a", purpose="steps_cards")
    schema = {"type": "object", "properties": {"rows": {"type": "array", "items": {"type": "string"}}}}

    def dimension():
        provider.evaluate_structured(
            "dimension",
            response_schema={"type": "object", "properties": {}},
            context=LLMCallContext(tenant_id="tenant_a", purpose="description_judge"),
        )

    dimension()
    provider.evaluate_structured("ledger", response_schema=schema, context=context)
    provider.evaluate_structured(
        "ledger", response_schema=schema, context=context, request_timeout_seconds=480.0, max_retries=0, num_retries=0
    )
    dimension()

    assert [(row["timeout"], row.get("max_retries", 2), row["num_retries"]) for row in captured] == [
        (240.0, 2, 2),
        (240.0, 2, 2),
        (480.0, 0, 0),
        (240.0, 2, 2),
    ]
    assert compute_request_fingerprint(captured[1]) == compute_request_fingerprint(captured[2])
    assert normalize_request_params(captured[1]) == normalize_request_params(captured[2])
