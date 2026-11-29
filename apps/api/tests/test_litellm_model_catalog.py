import io
import ssl

import certifi
import pytest

from app.providers import model_catalog
from app.providers.litellm_provider import LiteLLMProvider
from app.providers.llm_call_context import EXCLUDED_SIM_LLM_CALL_CONTEXT
from app.providers.model_catalog import (
    SUPPORTED_MODEL_IDS,
    _default_http_get,
    fetch_model_catalog,
    parse_model_ids,
    resolve_required_model,
)


GEMINI_37_FLASH = "gemini/gemini-3.7-flash"
GEMINI_38_FLASH = "gemini/gemini-3.8-flash"
GEMINI_4_ARGON = "gemini/gemini-4-argon"
GEMINI_4_HYDROGEN = "gemini/gemini-4-hydrogen"
GEMINI_4_NEON = "gemini/gemini-4-neon"
GATEWAY_MODEL_PAYLOAD = {
    "data": [
        {"id": "nto.gemini-3.1-pro-preview-customtools"},
        {"id": "nto.gemini-3.7-flash"},
        {"id": "gemini-3.8-flash"},
        {"id": "nto.gemini-4-argon"},
        {"id": "nto.gemini-4-hydrogen"},
        {"id": "nto.gemini-4-neon"},
        {"id": "nto.gemini-live-2.5-flash-native-audio"},
    ]
}


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict:
        return self._payload


class _FakeUrlopenResponse:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self) -> bytes:
        return b'{"data": []}'


def test_default_http_get_uses_certifi_verified_context(monkeypatch):
    certifi_bundle = "/test/certifi.pem"
    verified_context = object()

    def _create_default_context(*, cafile: str):
        assert cafile == certifi_bundle
        return verified_context

    def _urlopen(request, *, timeout: float, context: object):
        assert request.full_url == "https://litellm.local/v1/models"
        assert timeout == 10.0
        assert context is verified_context
        return _FakeUrlopenResponse()

    monkeypatch.setattr(certifi, "where", lambda: certifi_bundle)
    monkeypatch.setattr(ssl, "create_default_context", _create_default_context)
    monkeypatch.setattr(model_catalog.urllib_request, "urlopen", _urlopen)

    response = _default_http_get(
        "https://litellm.local/v1/models",
        headers={"Authorization": "Bearer sk-test"},
        timeout=10.0,
    )

    assert response.status_code == 200
    assert response.json() == {"data": []}


def test_default_http_get_preserves_http_error_status_and_payload(monkeypatch):
    error = model_catalog.urllib_error.HTTPError(
        "https://litellm.local/v1/models",
        403,
        "Forbidden",
        hdrs=None,
        fp=io.BytesIO(b'{"detail": "forbidden"}'),
    )

    def _urlopen(request, *, timeout: float, context: object):
        raise error

    monkeypatch.setattr(model_catalog.urllib_request, "urlopen", _urlopen)

    with error:
        response = _default_http_get(
            "https://litellm.local/v1/models",
            headers={"Authorization": "Bearer sk-test"},
            timeout=10.0,
        )

        assert response.status_code == 403
        assert response.json() == {"detail": "forbidden"}
        assert error.closed


def test_default_http_get_maps_url_error_to_models_unavailable(monkeypatch):
    def _urlopen(request, *, timeout: float, context: object):
        raise model_catalog.urllib_error.URLError("unavailable")

    monkeypatch.setattr(model_catalog.urllib_request, "urlopen", _urlopen)

    with pytest.raises(RuntimeError, match="^provider_litellm_models_unavailable$"):
        _default_http_get(
            "https://litellm.local/v1/models",
            headers={"Authorization": "Bearer sk-test"},
            timeout=10.0,
        )


def test_parse_model_ids_reads_model_name_and_litellm_params_model():
    payload = {
        "data": [
            {"id": "claude-opus-4-6"},
            {"model_name": "chatgpt/gpt-5.2"},
            {"litellm_params": {"model": "gpt-5.3-codex"}},
            {"model_name": "anthropic/claude-opus-4-6", "litellm_params": {"model": "anthropic/claude-opus-4-6"}},
            {"model_name": 1234, "litellm_params": {"model": None}},
        ]
    }

    ids = parse_model_ids(payload)

    assert "chatgpt/gpt-5.2" in ids
    assert "gpt-5.3-codex" in ids
    assert "claude-opus-4-6" in ids
    assert "anthropic/claude-opus-4-6" in ids
    assert "1234" not in ids


def test_fetch_model_catalog_returns_snapshot_when_required_models_present():
    payload = {
        "data": [
            {"id": model_id}
            for model_id in SUPPORTED_MODEL_IDS
        ]
    }
    calls: list[str] = []

    def _http_get(url: str, *, headers: dict[str, str], timeout: float) -> _FakeResponse:
        assert headers["Authorization"] == "Bearer sk-test"
        assert timeout == 10.0
        calls.append(url)
        assert url == "https://litellm.local/v1/models"
        return _FakeResponse(200, payload)

    snapshot = fetch_model_catalog(
        base_url="https://litellm.local",
        api_key="sk-test",
        http_get=_http_get,
    )

    assert snapshot.defaults_by_agent == {
        "codesign": GEMINI_4_NEON,
        "assistant": GEMINI_4_HYDROGEN,
        "evaluator": GEMINI_4_HYDROGEN,
        "feedback_chat": GEMINI_4_HYDROGEN,
    }
    assert snapshot.required_models == (GEMINI_4_NEON, GEMINI_4_HYDROGEN)
    assert snapshot.supported_models == SUPPORTED_MODEL_IDS
    assert set(snapshot.available_models) >= set(SUPPORTED_MODEL_IDS)
    assert snapshot.resolved_models_by_supported == {
        model_id: model_id for model_id in SUPPORTED_MODEL_IDS
    }
    assert snapshot.missing_required_models == ()
    assert calls == ["https://litellm.local/v1/models"]


def test_fetch_model_catalog_rejects_gateway_missing_configured_default():
    payload = {
        "data": [
            {"id": "nto.gemini-3.1-pro-preview-customtools"},
            {"id": "nto.gemini-live-2.5-flash-native-audio"},
        ]
    }

    with pytest.raises(RuntimeError) as exc_info:
        fetch_model_catalog(
            base_url="https://litellm.local",
            api_key="sk-test",
            http_get=lambda *_args, **_kwargs: _FakeResponse(200, payload),
        )

    assert str(exc_info.value) == (
        f"provider_litellm_required_models_missing:{GEMINI_4_HYDROGEN},{GEMINI_4_NEON}"
    )


def test_required_models_include_distinct_configured_agent_defaults(monkeypatch):
    monkeypatch.setenv("AIW_MODEL_EVALUATOR", "anthropic/claude-opus-4-6")
    model_catalog.get_settings.cache_clear()

    try:
        assert model_catalog.required_model_ids() == (
            GEMINI_4_NEON,
            GEMINI_4_HYDROGEN,
            "anthropic/claude-opus-4-6",
        )
        with pytest.raises(RuntimeError) as exc_info:
            fetch_model_catalog(
                base_url="https://litellm.local",
                api_key="sk-test",
                http_get=lambda *_args, **_kwargs: _FakeResponse(
                    200, GATEWAY_MODEL_PAYLOAD
                ),
            )
        assert str(exc_info.value) == (
            "provider_litellm_required_models_missing:anthropic/claude-opus-4-6"
        )
    finally:
        model_catalog.get_settings.cache_clear()


def test_resolve_required_model_prefers_nto_gemini_38_flash_over_bare_route() -> None:
    available = {"gemini-3.8-flash", "nto.gemini-3.8-flash"}
    assert resolve_required_model(available, GEMINI_38_FLASH) == "nto.gemini-3.8-flash"


@pytest.mark.parametrize(
    "served_id",
    ("gemini-3.5-flash", "gemini-3.7-flash-lite"),
)
def test_resolve_required_model_does_not_fuzzy_match_other_gemini_flash_routes(served_id: str) -> None:
    assert resolve_required_model({served_id}, GEMINI_37_FLASH) is None


def test_model_capabilities_preserve_each_supported_models_behavior() -> None:
    actual = {
        model_id: (
            capability.supports_reasoning_effort,
            capability.supports_thinking_budget,
            capability.xhigh_allowed,
            capability.mutation_style,
        )
        for model_id, capability in model_catalog.MODEL_CAPABILITIES.items()
    }

    assert actual == {
        "gpt-5.3-codex": (True, False, True, "patch"),
        "chatgpt/gpt-5.2": (True, False, True, "patch"),
        "gemini/gemini-3.1-pro-preview": (False, False, False, "edit_write"),
        "gemini/gemini-3.1-flash-lite": (False, False, False, "edit_write"),
        "gemini/gemini-3.5-transcribe": (False, False, False, "edit_write"),
        GEMINI_37_FLASH: (True, False, False, "edit_write"),
        GEMINI_4_ARGON: (True, False, False, "edit_write"),
        GEMINI_4_HYDROGEN: (True, False, False, "edit_write"),
        GEMINI_4_NEON: (True, False, False, "edit_write"),
        "gemini/gemini-3.8-flash": (True, False, False, "edit_write"),
        "anthropic/claude-opus-4-6": (False, True, False, "edit_write"),
    }
    assert set(actual) == set(SUPPORTED_MODEL_IDS)
    assert model_catalog.MODEL_CAPABILITIES[GEMINI_4_HYDROGEN] == model_catalog.MODEL_CAPABILITIES[GEMINI_4_ARGON]


def test_neon_catalog_resolves_gateway_alias_with_hydrogen_capabilities() -> None:
    assert GEMINI_4_NEON in SUPPORTED_MODEL_IDS
    assert model_catalog.MODEL_CAPABILITIES[GEMINI_4_NEON] == model_catalog.MODEL_CAPABILITIES[GEMINI_4_HYDROGEN]
    assert model_catalog.MODEL_CAPABILITIES[GEMINI_4_NEON].supports_temperature is False
    route = "nto.gemini-4-neon"
    assert route in model_catalog.MODEL_ID_ALIASES[GEMINI_4_NEON]
    assert resolve_required_model({route, "gemini-4-neon"}, GEMINI_4_NEON) == route


@pytest.mark.parametrize(("agent", "expected"), [
    ("codesign", GEMINI_4_NEON),
    ("assistant", GEMINI_4_HYDROGEN),
    ("evaluator", GEMINI_4_HYDROGEN),
    ("feedback_chat", GEMINI_4_HYDROGEN),
])
def test_default_model_for_agent_prefers_per_agent_env_override(monkeypatch, agent, expected) -> None:
    setting = f"AIW_MODEL_{agent.upper()}"
    monkeypatch.delenv(setting, raising=False)
    model_catalog.get_settings.cache_clear()

    try:
        assert model_catalog.DEFAULT_MODEL_BY_AGENT[agent] == expected
        assert model_catalog.default_model_for_agent(agent) == expected
        monkeypatch.setenv(setting, "  chatgpt/gpt-5.2  ")
        model_catalog.get_settings.cache_clear()
        assert model_catalog.default_model_for_agent(agent) == "chatgpt/gpt-5.2"
    finally:
        model_catalog.get_settings.cache_clear()


def test_agent_environment_overrides_are_independent(monkeypatch):
    from app.core.config import Settings

    monkeypatch.setenv("AIW_MODEL_CODESIGN", "chatgpt/gpt-5.2")
    monkeypatch.setenv("AIW_MODEL_FEEDBACK_CHAT", "gpt-5.3-codex")
    monkeypatch.delenv("AIW_MODEL_ASSISTANT", raising=False)
    monkeypatch.delenv("AIW_MODEL_EVALUATOR", raising=False)
    monkeypatch.setattr(model_catalog, "get_settings", Settings)

    assert model_catalog.default_models_by_agent() == {
        "codesign": "chatgpt/gpt-5.2",
        "assistant": GEMINI_4_HYDROGEN,
        "evaluator": GEMINI_4_HYDROGEN,
        "feedback_chat": "gpt-5.3-codex",
    }


def test_resolve_required_model_rejects_retired_gemini_flash_lite_preview():
    assert (
        resolve_required_model(
            {"gemini/gemini-3.1-flash-lite-preview"},
            "gemini/gemini-3.1-flash-lite",
        )
        is None
    )


def test_fetch_model_catalog_prefers_exact_evaluator_id_when_bedrock_alias_is_also_served():
    payload = {
        "data": [{"id": model_id} for model_id in SUPPORTED_MODEL_IDS]
        + [{"id": "bedrock/global.anthropic.claude-opus-4-6-v1"}]
    }

    def _http_get(url: str, *, headers: dict[str, str], timeout: float) -> _FakeResponse:
        assert headers["Authorization"] == "Bearer sk-test"
        assert timeout == 10.0
        assert url == "https://litellm.local/v1/models"
        return _FakeResponse(200, payload)

    snapshot = fetch_model_catalog(
        base_url="https://litellm.local",
        api_key="sk-test",
        http_get=_http_get,
    )

    assert snapshot.resolved_models_by_supported["anthropic/claude-opus-4-6"] == "anthropic/claude-opus-4-6"


def test_fetch_model_catalog_prefers_served_route_id_over_bedrock_backing_model():
    models_payload = {
        "data": [
            {"id": model_id}
            for model_id in SUPPORTED_MODEL_IDS
            if model_id != "anthropic/claude-opus-4-6"
        ]
        + [
            {
                "id": "claude-opus-4-6",
            }
        ]
    }

    def _http_get(url: str, *, headers: dict[str, str], timeout: float) -> _FakeResponse:
        assert headers["Authorization"] == "Bearer sk-test"
        assert timeout == 10.0
        assert url == "https://litellm.local/v1/models"
        return _FakeResponse(200, models_payload)

    snapshot = fetch_model_catalog(
        base_url="https://litellm.local",
        api_key="sk-test",
        http_get=_http_get,
    )

    assert snapshot.resolved_models_by_supported["anthropic/claude-opus-4-6"] == "claude-opus-4-6"


def test_fetch_model_catalog_resolves_provider_prefixed_model_ids():
    payload = {
        "data": [
            {"model_name": "openai.gpt-5.3-codex", "litellm_params": {"model": "azure/gpt-5.3-codex"}},
            {"model_name": "openai.gpt-5.2", "litellm_params": {"model": "azure/gpt-5.2-2025-12-11"}},
            {
                "model_name": "google.gemini-3.1-pro-preview",
                "litellm_params": {"model": "vertex_ai/gemini-3.1-pro-preview"},
            },
            {
                "model_name": "google.gemini-3.1-flash-lite",
                "litellm_params": {"model": "vertex_ai/gemini-3.1-flash-lite"},
            },
            {"model_name": "nto.gemini-3.7-flash"},
            {"model_name": "nto.gemini-3.5-transcribe"},
            {"model_name": "gemini-3.8-flash"},
            {"model_name": "nto.gemini-4-argon"},
            {"model_name": "nto.gemini-4-hydrogen"},
            {"model_name": "nto.gemini-4-neon"},
            {
                "model_name": "anthropic.claude-4.6-opus",
                "litellm_params": {"model": "bedrock/global.anthropic.claude-opus-4-6-v1"},
            },
        ]
    }

    def _http_get(url: str, *, headers: dict[str, str], timeout: float) -> _FakeResponse:
        assert headers["Authorization"] == "Bearer sk-test"
        assert timeout == 10.0
        assert url == "https://litellm.local/v1/models"
        return _FakeResponse(200, payload)

    snapshot = fetch_model_catalog(
        base_url="https://litellm.local",
        api_key="sk-test",
        http_get=_http_get,
    )

    assert snapshot.resolved_models_by_supported["gpt-5.3-codex"] == "openai.gpt-5.3-codex"
    assert snapshot.resolved_models_by_supported["chatgpt/gpt-5.2"] == "openai.gpt-5.2"
    assert snapshot.resolved_models_by_supported["gemini/gemini-3.1-pro-preview"] == "google.gemini-3.1-pro-preview"
    assert snapshot.resolved_models_by_supported["gemini/gemini-3.1-flash-lite"] == "google.gemini-3.1-flash-lite"
    assert snapshot.resolved_models_by_supported["gemini/gemini-3.5-transcribe"] == "nto.gemini-3.5-transcribe"
    assert snapshot.resolved_models_by_supported["gemini/gemini-3.7-flash"] == "nto.gemini-3.7-flash"
    assert snapshot.resolved_models_by_supported[GEMINI_4_HYDROGEN] == "nto.gemini-4-hydrogen"
    assert snapshot.resolved_models_by_supported["gemini/gemini-3.8-flash"] == "gemini-3.8-flash"
    assert snapshot.resolved_models_by_supported["anthropic/claude-opus-4-6"] == "anthropic.claude-4.6-opus"


def test_fetch_model_catalog_raises_models_unavailable_for_403():
    def _http_get(url: str, *, headers: dict[str, str], timeout: float) -> _FakeResponse:
        assert url == "https://litellm.local/v1/models"
        assert headers["Authorization"] == "Bearer sk-test"
        assert timeout == 10.0
        return _FakeResponse(
            403,
            {"detail": "Virtual key is not allowed to call this route."},
        )

    with pytest.raises(RuntimeError, match="^provider_litellm_models_unavailable$"):
        fetch_model_catalog(
            base_url="https://litellm.local",
            api_key="sk-test",
            http_get=_http_get,
        )


def test_resolve_required_model_prefers_non_codex_variant_for_chatgpt_5_2():
    available = {"openai.gpt-5.2-codex", "openai.gpt-5.2-chat"}
    resolved = resolve_required_model(available, "chatgpt/gpt-5.2")
    assert resolved == "openai.gpt-5.2-chat"


def test_resolve_required_model_token_matches_by_catalog_alias_order():
    available = {
        "anthropic/claude-4.6-opus-live",
        "bedrock/global.anthropic.claude-opus-4-6-v1-live",
    }

    resolved = resolve_required_model(available, "anthropic/claude-opus-4-6")

    assert resolved == "anthropic/claude-4.6-opus-live"


def test_hydrogen_is_required_for_default_chat():
    with pytest.raises(RuntimeError, match="^provider_litellm_required_models_missing:gemini/gemini-4-hydrogen$"):
        fetch_model_catalog(base_url="https://litellm.local", api_key="sk-test",
            http_get=lambda *_args, **_kwargs: _FakeResponse(200, {"data": [
                {"id": "nto.gemini-4-neon"}, {"id": "nto.gemini-4-argon"}]}))


def test_transcription_model_does_not_resolve_other_routes_when_missing():
    assert model_catalog.resolve_supported_models({"nto.gemini-3.5-transcribe"}) == {
        "gemini/gemini-3.5-transcribe": "nto.gemini-3.5-transcribe",
    }
    assert resolve_required_model({"nto.gemini-3.5-transcribe-live"}, model_catalog.TRANSCRIPTION_MODEL_ID) is None


def test_missing_transcription_route_only_blocks_transcription_provider(monkeypatch):
    snapshot = fetch_model_catalog(
        base_url="https://litellm.local",
        api_key="sk-test",
        http_get=lambda *_args, **_kwargs: _FakeResponse(200, GATEWAY_MODEL_PAYLOAD),
    )
    monkeypatch.setattr("app.providers.litellm_provider.get_model_catalog_snapshot", lambda: snapshot)

    with pytest.raises(RuntimeError, match="^provider_model_unavailable$"):
        LiteLLMProvider(
            agent_type="assistant",
            model_override=model_catalog.TRANSCRIPTION_MODEL_ID,
        )


@pytest.mark.parametrize("route", ["audio", "customtools"])
def test_argon_required_model_excludes_specialized_routes(route):
    available = {f"nto.gemini-4-argon-{route}"}
    assert resolve_required_model(available, GEMINI_4_ARGON) is None
    assert resolve_required_model(available | {"nto.gemini-4-argon"}, GEMINI_4_ARGON) == "nto.gemini-4-argon"


@pytest.mark.parametrize("served", ["nto.gemini-4-hydrogen", None])
def test_provider_uses_hydrogen_gateway_route_for_default_assistant(served):
    snapshot = fetch_model_catalog(
        base_url="https://litellm.local",
        api_key="sk-test",
        http_get=lambda *_args, **_kwargs: _FakeResponse(200, GATEWAY_MODEL_PAYLOAD),
    )

    def completion(**kwargs):
        assert kwargs["model"] == "nto.gemini-4-hydrogen"
        assert "parallel_tool_calls" not in kwargs
        assert kwargs["extra_body"] == {"reasoning_effort": "medium"}
        response = {"choices": [{"message": {"content": "ok"}}]}
        if served is not None:
            response["model"] = served
        return response

    provider = LiteLLMProvider(
        agent_type="assistant",
        completion_fn=completion,
        available_models=snapshot.available_models,
        resolved_models_by_supported=snapshot.resolved_models_by_supported,
    )
    output = provider.contextual_hint("Hint", context=EXCLUDED_SIM_LLM_CALL_CONTEXT)

    assert output.model_served == served


def test_default_codesign_sends_neon_at_high_effort():
    snapshot = fetch_model_catalog(
        base_url="https://litellm.local",
        api_key="sk-test",
        http_get=lambda *_args, **_kwargs: _FakeResponse(200, GATEWAY_MODEL_PAYLOAD),
    )

    def completion(**kwargs):
        assert kwargs["model"] == "nto.gemini-4-neon"
        assert kwargs["extra_body"] == {"reasoning_effort": "high"}
        return {"choices": [{"message": {"content": "generated"}}]}

    provider = LiteLLMProvider(
        agent_type="codesign",
        completion_fn=completion,
        available_models=snapshot.available_models,
        resolved_models_by_supported=snapshot.resolved_models_by_supported,
    )
    assert provider.generate_variant("Fixture", context=EXCLUDED_SIM_LLM_CALL_CONTEXT).content == "generated"
