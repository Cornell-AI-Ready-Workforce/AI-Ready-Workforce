from __future__ import annotations

from decimal import Decimal
from importlib.metadata import version

import pytest
from litellm import ModelResponse
from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.model_calls import LLMCallRecordModel
from app.providers.llm_call_context import LLMCallContext
from app.providers.litellm_provider import LiteLLMProvider
from app.db import llm_call_records


ACTUAL_RESPONSE_MODEL = "gpt-5.2-2025-12-11"


def _settings(monkeypatch, *, base_url: str = "https://litellm.local/v1"):
    settings = get_settings()
    monkeypatch.setattr(settings, "litellm_base_url", base_url)
    monkeypatch.setattr(settings, "litellm_api_key", "sk-test")
    monkeypatch.setattr(settings, "provider_request_timeout_seconds", 45.0)
    return settings


def _context() -> LLMCallContext:
    return LLMCallContext(
        tenant_id="tenant_a",
        purpose="assistant_hint",
        session_id="session-cost-capture",
    )


def _provider(*, completion_fn) -> LiteLLMProvider:
    return LiteLLMProvider(
        agent_type="assistant",
        model_override="chatgpt/gpt-5.2",
        completion_fn=completion_fn,
        available_models={"openai.gpt-5.2"},
        resolved_models_by_supported={"chatgpt/gpt-5.2": "openai.gpt-5.2"},
    )


def _response(
    *,
    model: str = ACTUAL_RESPONSE_MODEL,
    hidden_params: dict | None = None,
    response_headers: dict | None = None,
    usage: dict | None = None,
) -> dict:
    response = {
        "id": "response-cost-capture",
        "model": model,
        "choices": [{"message": {"content": "bounded hint"}}],
        "usage": usage
        or {
            "prompt_tokens": 100,
            "completion_tokens": 25,
            "total_tokens": 125,
        },
    }
    if hidden_params is not None:
        response["_hidden_params"] = hidden_params
    if response_headers is not None:
        response["_response_headers"] = response_headers
    return response


def _capture_record(monkeypatch) -> dict:
    captured: dict = {}

    def _record(**kwargs) -> None:
        captured.update(kwargs)

    monkeypatch.setattr(llm_call_records, "record_llm_call", _record)
    return captured


def _gateway_response(payload: dict, as_object: bool) -> dict | ModelResponse:
    if not as_object:
        return payload
    response = ModelResponse(**payload)
    response._hidden_params = {"custom_llm_provider": "openai", "provider_response_model": payload["model"]}
    return response


def test_provider_reported_hidden_cost_is_captured_before_local_calculation(monkeypatch) -> None:
    _settings(monkeypatch)
    captured = _capture_record(monkeypatch)

    import litellm.cost_calculator as cost_calculator

    def _unexpected_local_calculation(**_kwargs):
        raise AssertionError("provider-reported cost must win")

    monkeypatch.setattr(cost_calculator, "completion_cost", _unexpected_local_calculation)
    provider = _provider(
        completion_fn=lambda **_kwargs: _response(
            hidden_params={
                "additional_headers": {
                    "llm_provider-x-litellm-response-cost": "0.001250"
                }
            }
        )
    )

    provider.contextual_hint("Give one hint.", context=_context())

    assert captured["cost_usd"] == Decimal("0.001250")
    assert captured["cost_source"] == "provider_reported"
    assert captured["priced_model_id"] == ACTUAL_RESPONSE_MODEL
    assert captured["pricing_catalog_version"] is None


def test_provider_reported_header_cost_works_with_custom_base_url(monkeypatch) -> None:
    _settings(monkeypatch, base_url="https://custom-gateway.example.test/openai/v1")
    captured_record = _capture_record(monkeypatch)
    captured_request: dict = {}

    def _completion(**kwargs):
        captured_request.update(kwargs)
        return _response(response_headers={"x-litellm-response-cost": "0.0025"})

    provider = _provider(completion_fn=_completion)
    provider.contextual_hint("Give one hint.", context=_context())

    assert captured_request["base_url"] == "https://custom-gateway.example.test/openai/v1"
    assert captured_record["cost_usd"] == Decimal("0.0025")
    assert captured_record["cost_source"] == "provider_reported"
    assert captured_record["priced_model_id"] == ACTUAL_RESPONSE_MODEL


@pytest.mark.parametrize("reported,source,served_model,list_cost,suffix", [
    (reported, source, served_model, list_cost, suffix)
    for reported in ["0", "0.0025"]
    for source in ["direct", "additional_headers", "headers", "_response_headers"]
    for served_model, list_cost, suffix in [
        ("nto.gemini-3.8-flash", "0.00016875", ""),
        ("nto.gemini-4-argon", "0.0009", "+aiw-l280"),
    ]
    if served_model == "nto.gemini-3.8-flash" or source == "direct"
])
def test_zero_reported_cost_uses_list_price_and_nonzero_wins(
    monkeypatch, served_model, list_cost, suffix, source, reported,
) -> None:
    _settings(monkeypatch)
    captured = _capture_record(monkeypatch)
    headers = {"x-litellm-response-cost": reported}
    response = _response(model=served_model)
    if source == "_response_headers":
        response[source] = headers
    else:
        response["_hidden_params"] = {"response_cost": reported} if source == "direct" else {source: headers}
    _provider(completion_fn=lambda **_kwargs: response).contextual_hint("Give one hint.", context=_context())

    assert captured["cost_usd"] == Decimal(list_cost if reported == "0" else reported)
    assert captured["cost_source"] == ("litellm_calculated" if reported == "0" else "provider_reported")
    assert captured["priced_model_id"] == (served_model.replace("nto.", "gemini/").replace("vertex_ai/", "gemini/") if reported == "0" else served_model)
    assert captured["pricing_catalog_version"] == (f"litellm-{version('litellm')}{suffix}" if reported == "0" else None)


@pytest.mark.parametrize("served_model", ["nto.gemini-3.8-flash", "nto.gemini-4-argon"])
def test_zero_cost_sources_do_not_hide_a_later_nonzero_header(monkeypatch, served_model) -> None:
    _settings(monkeypatch)
    captured = _capture_record(monkeypatch)
    response = _response(model=served_model, hidden_params={
        "response_cost": 0,
        "additional_headers": {"x-litellm-response-cost": "0"},
        "headers": {"x-litellm-response-cost": 0, "llm_provider-x-litellm-response-cost": "0.0025"},
    })
    _provider(completion_fn=lambda **_kwargs: response).contextual_hint("Give one hint.", context=_context())

    assert captured["cost_usd"] == Decimal("0.0025")
    assert captured["cost_source"] == "provider_reported"
    assert captured["priced_model_id"] == served_model


def test_calculated_cost_uses_actual_response_model_after_request_alias_resolution(
    monkeypatch,
) -> None:
    _settings(monkeypatch)
    captured_record = _capture_record(monkeypatch)
    captured_calculation: dict = {}

    import litellm.cost_calculator as cost_calculator

    def _completion_cost(**kwargs) -> float:
        captured_calculation.update(kwargs)
        return 0.0042

    monkeypatch.setattr(cost_calculator, "completion_cost", _completion_cost)
    provider = _provider(completion_fn=lambda **_kwargs: _response())

    provider.contextual_hint("Give one hint.", context=_context())

    assert captured_calculation["model"] == ACTUAL_RESPONSE_MODEL
    assert captured_calculation["completion_response"]["model"] == ACTUAL_RESPONSE_MODEL
    assert captured_calculation["optional_params"] == {
        "extra_body": {"reasoning_effort": "medium"}
    }
    assert captured_record["cost_usd"] == Decimal("0.0042")
    assert captured_record["cost_source"] == "litellm_calculated"
    assert captured_record["priced_model_id"] == ACTUAL_RESPONSE_MODEL
    assert captured_record["pricing_catalog_version"] == f"litellm-{version('litellm')}"


def test_response_cache_hit_without_provider_cost_is_unpriced_not_zero_not_full_price(
    monkeypatch,
) -> None:
    """A LiteLLM response-cache hit (``_hidden_params.cache_hit``) with no
    provider-reported cost is recorded as explicitly unpriced. completion_cost is
    NOT consulted here (this test does not mock it): on litellm 1.97.0 it ignores
    cache_hit and returns the full catalog price, which would be a misleading
    charge for a call served entirely from cache. Never a hard 0, never full
    price."""
    _settings(monkeypatch)
    captured = _capture_record(monkeypatch)

    import litellm.cost_calculator as cost_calculator

    def _unexpected_local_calculation(**_kwargs):
        raise AssertionError("a response-cache hit must not enter completion_cost")

    monkeypatch.setattr(cost_calculator, "completion_cost", _unexpected_local_calculation)
    provider = _provider(
        completion_fn=lambda **_kwargs: _response(hidden_params={"cache_hit": True})
    )

    provider.contextual_hint("Give one hint.", context=_context())

    assert captured["cost_usd"] is None
    assert captured["cost_source"] == "unpriced"
    assert captured["priced_model_id"] == ACTUAL_RESPONSE_MODEL
    assert captured["pricing_catalog_version"] == f"litellm-{version('litellm')}"


def test_prefix_cache_hit_is_priced_at_the_discounted_rate_via_cached_tokens(
    monkeypatch,
) -> None:
    """A provider prefix-cache hit is surfaced via
    usage.prompt_tokens_details.cached_tokens (NOT the cache_hit flag) and is
    priced by the REAL completion_cost at the discounted cache-read rate — proving
    the cache-friendly prompt ordering's savings are captured. completion_cost is
    intentionally un-mocked here to pin the real litellm 1.97.0 path."""
    _settings(monkeypatch)
    captured = _capture_record(monkeypatch)

    provider = _provider(
        completion_fn=lambda **_kwargs: _response(
            usage={
                "prompt_tokens": 100,
                "completion_tokens": 25,
                "total_tokens": 125,
                "prompt_tokens_details": {"cached_tokens": 100},
            }
        )
    )

    provider.contextual_hint("Give one hint.", context=_context())

    assert captured["cost_source"] == "litellm_calculated"
    # 100 cached input tokens billed at the cache-read rate + 25 output tokens,
    # strictly below the 0.000525 full price for the same 100/25 split.
    assert captured["cost_usd"] is not None
    assert Decimal("0") < captured["cost_usd"] < Decimal("0.000525")
    assert captured["priced_model_id"] == ACTUAL_RESPONSE_MODEL


def test_cache_hit_with_provider_reported_cost_records_discounted_value(monkeypatch) -> None:
    """When LiteLLM reports the discounted cache cost, the provider-reported
    value wins over any local calculation."""
    _settings(monkeypatch)
    captured = _capture_record(monkeypatch)

    import litellm.cost_calculator as cost_calculator

    def _unexpected_local_calculation(**_kwargs):
        raise AssertionError("provider-reported discounted cache cost must win")

    monkeypatch.setattr(cost_calculator, "completion_cost", _unexpected_local_calculation)
    provider = _provider(
        completion_fn=lambda **_kwargs: _response(
            hidden_params={"cache_hit": True, "response_cost": "0.00005"}
        )
    )

    provider.contextual_hint("Give one hint.", context=_context())

    assert captured["cost_usd"] == Decimal("0.00005")
    assert captured["cost_source"] == "provider_reported"
    assert captured["priced_model_id"] == ACTUAL_RESPONSE_MODEL


@pytest.mark.parametrize("served_model", ["nto.gemini-3.7-flash", "nto.gemini-3.8-flash"])
@pytest.mark.parametrize("response_object", [False, True])
def test_gateway_alias_is_priced_with_canonical_catalog_model(monkeypatch, served_model, response_object) -> None:
    _settings(monkeypatch)
    captured = _capture_record(monkeypatch)
    response = _gateway_response(_response(model=served_model), response_object)
    provider = _provider(completion_fn=lambda **_kwargs: response)

    provider.contextual_hint("Give one hint.", context=_context())

    assert captured["cost_usd"] == Decimal("0.00016875")
    assert captured["cost_source"] == "litellm_calculated"
    assert captured["priced_model_id"] == served_model.replace("nto.", "gemini/").replace("vertex_ai/", "gemini/")
    assert captured["pricing_catalog_version"] == f"litellm-{version('litellm')}"
    if isinstance(response, ModelResponse):
        assert response.model == served_model
        assert response._hidden_params["custom_llm_provider"] == "openai"
    else:
        assert response["model"] == served_model


def test_unknown_actual_model_stays_unpriced(monkeypatch) -> None:
    _settings(monkeypatch)
    captured_record = _capture_record(monkeypatch)
    attempted_models: list[str] = []

    import litellm.cost_calculator as cost_calculator

    def _completion_cost(**kwargs) -> float:
        attempted_models.append(kwargs["model"])
        raise ValueError("model not in pinned catalog")

    monkeypatch.setattr(cost_calculator, "completion_cost", _completion_cost)
    provider = _provider(
        completion_fn=lambda **_kwargs: _response(model="private/deployment-v7")
    )

    provider.contextual_hint("Give one hint.", context=_context())

    assert attempted_models == []
    assert captured_record["cost_usd"] is None
    assert captured_record["cost_source"] == "unpriced"
    assert captured_record["priced_model_id"] == "private/deployment-v7"
    assert captured_record["pricing_catalog_version"] == f"litellm-{version('litellm')}"


def test_response_without_usage_is_unpriced_for_the_served_model(monkeypatch) -> None:
    _settings(monkeypatch)
    captured_record = _capture_record(monkeypatch)
    response = _response()
    del response["usage"]

    _provider(completion_fn=lambda **_kwargs: response).contextual_hint("Give one hint.", context=_context())

    assert (captured_record["cost_usd"], captured_record["cost_source"]) == (None, "unpriced")
    assert captured_record["priced_model_id"] == ACTUAL_RESPONSE_MODEL


@pytest.mark.parametrize("response_object,served_model,prompt_tokens,cached_tokens,expected,suffix", [
    (response_object, served_model, prompt_tokens, cached_tokens, expected, suffix)
    for response_object in [False, True]
    for served_model, prompt_tokens, cached_tokens, expected, suffix in [
        ("nto.gemini-4-argon", 1000, 200, "0.00924", "+aiw-l280"),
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


def test_completed_response_is_recorded_before_parse_error_propagates(monkeypatch, client) -> None:
    _settings(monkeypatch)
    response = _response(hidden_params={"response_cost": "0.00075"})
    response["choices"] = []
    provider = _provider(completion_fn=lambda **_kwargs: response)

    with pytest.raises(RuntimeError, match="^provider_litellm_empty_response$"):
        provider.contextual_hint("Malformed completed response.", context=_context())

    with SessionLocal() as db:
        record = db.execute(select(LLMCallRecordModel)).scalar_one()
    assert (record.prompt_tokens, record.completion_tokens, record.total_tokens) == (100, 25, 125)
    assert record.cost_usd == Decimal("0.0007500000")
    assert record.cost_source == "provider_reported"
    assert record.priced_model_id == ACTUAL_RESPONSE_MODEL


def test_catalog_alias_without_prices_is_unpriced_without_invoking_authenticator(
    monkeypatch,
) -> None:
    _settings(monkeypatch)
    captured_record = _capture_record(monkeypatch)
    calculation_attempted = False

    import litellm.cost_calculator as cost_calculator

    def _completion_cost(**_kwargs) -> float:
        nonlocal calculation_attempted
        calculation_attempted = True
        raise AssertionError("an unpriced catalog alias must not enter provider auth")

    monkeypatch.setattr(cost_calculator, "completion_cost", _completion_cost)
    provider = _provider(
        completion_fn=lambda **_kwargs: _response(model="chatgpt/gpt-5.2")
    )

    provider.contextual_hint("Give one hint.", context=_context())

    assert calculation_attempted is False
    assert captured_record["cost_usd"] is None
    assert captured_record["cost_source"] == "unpriced"
    assert captured_record["priced_model_id"] == "chatgpt/gpt-5.2"
    assert captured_record["pricing_catalog_version"] == f"litellm-{version('litellm')}"


def test_missing_context_production_call_is_rejected_pre_provider_and_durably_counted(
    monkeypatch,
    client,
) -> None:
    _settings(monkeypatch)
    provider_calls = 0

    def _completion(**_kwargs):
        nonlocal provider_calls
        provider_calls += 1
        return _response(hidden_params={"response_cost": 0.001})

    provider = _provider(completion_fn=_completion)

    with pytest.raises(RuntimeError, match="^provider_llm_accounting_context_missing$"):
        provider.contextual_hint("Call without accounting context.")

    assert provider_calls == 0

    from app.models import model_calls

    rejection_model = getattr(model_calls, "LLMAccountingRejectionModel")
    with SessionLocal() as db:
        rows = db.execute(select(rejection_model)).scalars().all()
    assert len(rows) == 1
    assert rows[0].reason == "missing_context"
    assert rows[0].provider == "litellm"
    assert rows[0].model_id_called == "chatgpt/gpt-5.2"
    assert rows[0].model_id_served == "openai.gpt-5.2"


def test_successful_production_call_is_tenant_attributed_with_cost_provenance(
    monkeypatch,
    client,
) -> None:
    _settings(monkeypatch)
    provider = _provider(
        completion_fn=lambda **_kwargs: _response(
            hidden_params={"response_cost": "0.00075"}
        )
    )

    provider.contextual_hint("Tenant-attributed call.", context=_context())

    with SessionLocal() as db:
        records = db.execute(select(LLMCallRecordModel)).scalars().all()
    assert len(records) == 1
    assert records[0].tenant_id == "tenant_a"
    assert records[0].cost_usd == Decimal("0.0007500000")
    assert records[0].cost_source == "provider_reported"
    assert records[0].priced_model_id == ACTUAL_RESPONSE_MODEL
    assert records[0].pricing_catalog_version is None
