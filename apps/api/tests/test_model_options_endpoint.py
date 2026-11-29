from app.core.config import get_settings
from app.providers.model_catalog import fetch_model_catalog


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
    status_code = 200

    def json(self) -> dict:
        return GATEWAY_MODEL_PAYLOAD


def test_model_options_endpoint_reports_supported_models_for_restricted_gateway(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "model_provider", "litellm")
    snapshot = fetch_model_catalog(
        base_url="https://litellm.local",
        api_key="sk-test",
        http_get=lambda *_args, **_kwargs: _FakeResponse(),
    )
    monkeypatch.setattr(
        "app.providers.model_catalog.get_model_catalog_snapshot",
        lambda: snapshot,
    )

    response = client.get("/v1/meta/model-options")

    assert response.status_code == 200
    payload = response.json()
    assert payload["required_models"] == [
        "gemini/gemini-4-neon", "gemini/gemini-4-hydrogen",
    ]
    assert payload["defaults_by_agent"]["assistant"] == "gemini/gemini-4-hydrogen"
    assert len(payload["options"]) == 11
    options_by_model = {option["model"]: option for option in payload["options"]}
    assert options_by_model["gemini/gemini-3.7-flash"]["available"] is True
    assert options_by_model["gemini/gemini-3.8-flash"]["available"] is True
    assert options_by_model["gemini/gemini-4-argon"]["available"] is True
    assert options_by_model["gemini/gemini-4-neon"]["resolved_model"] == "nto.gemini-4-neon"
    assert options_by_model["gemini/gemini-3.1-pro-preview"]["available"] is True
    for model_id in (
        "gpt-5.3-codex",
        "chatgpt/gpt-5.2",
        "gemini/gemini-3.1-flash-lite",
        "gemini/gemini-3.5-transcribe",
        "anthropic/claude-opus-4-6",
    ):
        assert options_by_model[model_id]["available"] is False
        assert options_by_model[model_id]["resolved_model"] is None


def test_smoke_model_options_does_not_require_litellm_catalog(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "model_provider", "smoke")

    def fail_catalog_fetch():
        raise RuntimeError("provider_litellm_base_url_missing")

    monkeypatch.setattr(
        "app.providers.model_catalog.get_model_catalog_snapshot",
        fail_catalog_fetch,
    )

    response = client.get("/v1/meta/model-options")

    assert response.status_code == 200
    payload = response.json()
    assert payload["model_provider"] == "smoke"
    assert payload["options"]
    assert all(option["available"] is False for option in payload["options"])
