from __future__ import annotations

from dataclasses import replace

import pytest

from app.providers.model_catalog import (
    CatalogSnapshot,
    SUPPORTED_MODEL_IDS,
    fetch_model_catalog,
    required_model_ids,
)
from scripts.check_managed_provider import validate_managed_provider


GATEWAY_MODEL_PAYLOAD = {
    "data": [
        {"id": "nto.gemini-3.1-pro-preview-customtools"},
        {"id": "nto.gemini-3.7-flash"},
        {"id": "gemini-3.8-flash"},
        {"id": "nto.gemini-4-argon"},
        {"id": "nto.gemini-4-hydrogen"},
        {"id": "nto.gemini-live-2.5-flash-native-audio"},
    ]
}
STEPS_ROUTES = {"nto.gemini-4-hydrogen", "nto.gemini-4-argon"}


class _FakeResponse:
    status_code = 200

    def json(self) -> dict:
        return GATEWAY_MODEL_PAYLOAD


def _clear_provider_env(monkeypatch) -> None:
    for key in (
        "AIW_MODEL_PROVIDER",
        "AIW_LITELLM_BASE_URL",
        "AIW_LITELLM_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)


def _catalog_snapshot() -> CatalogSnapshot:
    return CatalogSnapshot(
        required_models=required_model_ids(),
        supported_models=SUPPORTED_MODEL_IDS,
        available_models=frozenset(SUPPORTED_MODEL_IDS) | STEPS_ROUTES,
        resolved_models_by_supported={model_id: model_id for model_id in SUPPORTED_MODEL_IDS},
        missing_required_models=(),
        defaults_by_agent={
            "codesign": "gemini/gemini-3.8-flash",
            "assistant": "gemini/gemini-4-hydrogen",
            "evaluator": "gemini/gemini-4-argon",
            "feedback_chat": "gemini/gemini-4-argon",
        },
    )


def test_managed_provider_check_requires_litellm(monkeypatch) -> None:
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("AIW_MODEL_PROVIDER", "smoke")

    status = validate_managed_provider(fetch_catalog=lambda **_kwargs: _catalog_snapshot())

    assert status.ok is False
    assert status.reason == "model_provider_not_managed"


def test_managed_provider_check_requires_proxy_credentials(monkeypatch) -> None:
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("AIW_MODEL_PROVIDER", "litellm")
    monkeypatch.setenv("AIW_LITELLM_BASE_URL", "https://litellm.example/v1")

    status = validate_managed_provider(fetch_catalog=lambda **_kwargs: _catalog_snapshot())

    assert status.ok is False
    assert status.reason == "litellm_api_key_missing"


def test_managed_provider_check_validates_catalog(monkeypatch) -> None:
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("AIW_MODEL_PROVIDER", "litellm")
    monkeypatch.setenv("AIW_LITELLM_BASE_URL", "https://litellm.example/v1")
    monkeypatch.setenv("AIW_LITELLM_API_KEY", "sk-live")
    captured: dict[str, str] = {}

    def fetch_catalog(**kwargs) -> CatalogSnapshot:
        captured.update(kwargs)
        return _catalog_snapshot()

    status = validate_managed_provider(fetch_catalog=fetch_catalog)

    assert status.ok is True
    assert status.reason == "managed_provider_ready"
    assert status.required_model_count == 3
    assert status.available_model_count == len(SUPPORTED_MODEL_IDS) + len(STEPS_ROUTES)
    assert captured == {"base_url": "https://litellm.example/v1", "api_key": "sk-live"}


@pytest.mark.parametrize("route", sorted(STEPS_ROUTES))
def test_managed_provider_check_requires_exact_steps_routes(monkeypatch, route) -> None:
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("AIW_LITELLM_BASE_URL", "https://litellm.example/v1")
    monkeypatch.setenv("AIW_LITELLM_API_KEY", "sk-live")
    catalog = _catalog_snapshot()

    status = validate_managed_provider(
        fetch_catalog=lambda **_kwargs: replace(catalog, available_models=catalog.available_models - {route}),
    )

    assert not status.ok and status.reason == f"provider_litellm_required_route_missing:{route}"


def test_managed_provider_check_accepts_gateway_serving_required_default(monkeypatch) -> None:
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("AIW_MODEL_PROVIDER", "litellm")
    monkeypatch.setenv("AIW_LITELLM_BASE_URL", "https://litellm.example/v1")
    monkeypatch.setenv("AIW_LITELLM_API_KEY", "sk-live")

    def fetch_catalog(**kwargs) -> CatalogSnapshot:
        return fetch_model_catalog(
            **kwargs,
            http_get=lambda *_args, **_kwargs: _FakeResponse(),
        )

    status = validate_managed_provider(fetch_catalog=fetch_catalog)

    assert status.ok is True
    assert status.required_model_count == 3
    assert status.available_model_count == 6


def test_managed_provider_check_surfaces_catalog_failure(monkeypatch) -> None:
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("AIW_MODEL_PROVIDER", "litellm")
    monkeypatch.setenv("AIW_LITELLM_BASE_URL", "https://litellm.example/v1")
    monkeypatch.setenv("AIW_LITELLM_API_KEY", "sk-live")

    def fetch_catalog(**_kwargs) -> CatalogSnapshot:
        raise RuntimeError("provider_litellm_required_models_missing:gpt-5.3-codex")

    status = validate_managed_provider(fetch_catalog=fetch_catalog)

    assert status.ok is False
    assert status.reason == "provider_litellm_required_models_missing:gpt-5.3-codex"
