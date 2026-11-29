import pytest

from app.core.config import get_settings
from app.providers.litellm_provider import LiteLLMProvider
from app.providers.llm_call_context import LLMCallContext
from app.providers.request_fingerprint import compute_request_fingerprint, normalize_request_params
from app.db import llm_call_records


@pytest.mark.parametrize("model,temperature_supported", [
    ("gemini/gemini-3.8-flash", False),
    ("anthropic/claude-opus-4-6", True),
])
def test_sampling_and_recorded_fingerprint_match_wire(monkeypatch, model, temperature_supported):
    settings = get_settings()
    monkeypatch.setattr(settings, "litellm_base_url", "https://litellm.local/v1")
    monkeypatch.setattr(settings, "litellm_api_key", "sk-test")
    request, record = {}, {}
    route = "gateway." + model.split("/")[-1]

    def completion(**kwargs):
        request.update(kwargs)
        return {"choices": [{"message": {"content": "{}"}}]}

    monkeypatch.setattr(llm_call_records, "record_llm_call", lambda **kwargs: record.update(kwargs))
    monkeypatch.setattr("app.providers.litellm_provider.emit_ai_call_completed", lambda **kwargs: None)
    provider = LiteLLMProvider(
        agent_type="assistant",
        model_override=model,
        completion_fn=completion,
        available_models={route},
        resolved_models_by_supported={model: route},
    )
    context = LLMCallContext(tenant_id="tenant_a", purpose="sampling_test")
    provider.transcribe_audio(b"fixture", audio_format="webm", context=context)
    assert "seed" not in request

    assert ("temperature" in request) is temperature_supported
    assert ("temperature" in record["request_params"]) is temperature_supported
    assert record["request_fingerprint"] == compute_request_fingerprint(request)
    assert normalize_request_params(request).items() <= record["request_params"].items()
    if not temperature_supported:
        assert record["request_fingerprint"] != compute_request_fingerprint({**request, "temperature": 0})
