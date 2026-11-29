from decimal import Decimal
from importlib.metadata import version

import litellm
import pytest
from litellm import ModelResponse
from test_llm_cost_capture import (
    _capture_record,
    _context,
    _gateway_response,
    _provider,
    _response,
    _settings,
)


@pytest.mark.parametrize("response_object,served_model,prompt_tokens,cached_tokens,expected,suffix", [
    (response_object, served_model, prompt_tokens, cached_tokens, expected, suffix)
    for response_object in [False, True]
    for served_model, prompt_tokens, cached_tokens, expected, suffix in [
        ("nto.gemini-4-argon", 1000, 200, "0.00924", "+aiw-l280"),
        ("nto.gemini-4-neon", 1000, 200, "0.00693", "+aiw-l280"),
        ("nto.gemini-4-hydrogen", 1000, 200, "0.003465", "+aiw-l280"),
        ("nto.gemini-4-argon", 300000, 100000, "0.826", "+aiw-l280"),
        ("nto.gemini-3.8-flash", 1000, 200, "0.00174", ""),
        ("gemini/gemini-4-argon", 1000, 200, "0.00924", "+aiw-l280"),
        ("vertex_ai/gemini-4-argon", 1000, 200, "0.00924", "+aiw-l280"),
        ("gemini/gemini-3.8-flash", 1000, 200, "0.00174", ""),
        ("gemini-3.8-flash", 1000, 200, "0.00174", ""),
    ]
    if not response_object or served_model == "nto.gemini-3.8-flash" or prompt_tokens == 300000
])
def test_gateway_alias_prices_cached_and_thinking_tokens_once(
    monkeypatch, served_model, prompt_tokens, cached_tokens, expected, suffix, response_object,
) -> None:
    _settings(monkeypatch)
    if served_model == "nto.gemini-4-neon":
        monkeypatch.setitem(litellm.model_cost, "gemini/gemini-4-neon", {})
    captured = _capture_record(monkeypatch)
    payload = _response(model=served_model, usage={
        "prompt_tokens": prompt_tokens,
        "completion_tokens": 300,
        "total_tokens": prompt_tokens + 300,
        "prompt_tokens_details": {"cached_tokens": cached_tokens},
        "cache_read_input_tokens": cached_tokens,
        "completion_tokens_details": {"reasoning_tokens": 250},
    })
    response = _gateway_response(payload, response_object)
    provider = _provider(completion_fn=lambda **_kwargs: response)

    provider.contextual_hint("Give one hint.", context=_context())

    cost = captured["cost_usd"]
    assert cost is not None
    assert cost.quantize(Decimal("0.0000000001")) == Decimal(expected)
    assert captured["cost_source"] == "litellm_calculated"
    assert captured["priced_model_id"] == served_model.replace("nto.", "gemini/").replace("vertex_ai/", "gemini/")
    assert captured["pricing_catalog_version"] == f"litellm-{version('litellm')}{suffix}"
    if isinstance(response, ModelResponse):
        assert response.model == served_model
        assert response._hidden_params["custom_llm_provider"] == "openai"
    else:
        assert response["model"] == served_model
