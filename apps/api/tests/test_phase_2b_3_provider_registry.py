"""Phase 2B.3 — registry uses per-tenant resolver + cache."""

from __future__ import annotations

import pytest

from app.core.config import get_settings
from app.core.runtime_guard import collect_runtime_env_failures
from app.providers.litellm_provider import LiteLLMProvider
from app.providers.registry import (
    get_assistant_provider,
    get_codesign_provider,
    get_evaluator_provider,
    get_transcription_provider,
    invalidate_tenant_provider_cache,
)
from app.providers.smoke_provider import SmokeProvider


@pytest.mark.parametrize(
    "get_provider",
    (get_codesign_provider, get_assistant_provider, get_evaluator_provider, get_transcription_provider),
)
def test_provider_requires_tenant_scope(get_provider) -> None:
    with pytest.raises(ValueError, match="provider_tenant_id_required"):
        get_provider(tenant_id=None)


def test_model_resolution_precedence_is_caller_tenant_env_then_catalog_default(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "model_evaluator", "gemini/gemini-3.1-pro-preview")
    invalidate_tenant_provider_cache("tenant_a")

    assert get_evaluator_provider(tenant_id="tenant_a").model == "gemini/gemini-3.1-pro-preview"

    response = client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={"ai_policy": {"model_id": "anthropic/claude-opus-4-6"}},
    )
    assert response.status_code == 200
    assert get_evaluator_provider(tenant_id="tenant_a").model == "anthropic/claude-opus-4-6"

    provider = get_evaluator_provider(tenant_id="tenant_a", model_override="gpt-5.3-codex")
    assert provider.model == "gpt-5.3-codex"

    monkeypatch.setattr(settings, "model_evaluator", None)
    response = client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={"ai_policy": {}},
    )
    assert response.status_code == 200
    assert get_evaluator_provider(tenant_id="tenant_a").model == "gemini/gemini-4-hydrogen"


def test_cache_invalidation_after_tenant_config_update(client, admin_headers) -> None:
    """A second PUT to ai_policy invalidates the provider cache."""
    client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={"ai_policy": {"model_id": "anthropic/claude-opus-4-6"}},
    )
    p1 = get_evaluator_provider(tenant_id="tenant_a")
    assert p1.model == "anthropic/claude-opus-4-6"

    client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={"ai_policy": {"model_id": "gpt-5.3-codex"}},
    )
    p2 = get_evaluator_provider(tenant_id="tenant_a")
    assert p2.model == "gpt-5.3-codex"


def test_zero_retry_codesign_provider_does_not_leak_through_tenant_cache(client) -> None:
    zero_retry_codesign = get_codesign_provider(
        tenant_id="tenant_a",
        max_retries=0,
    )
    assert zero_retry_codesign.max_retries == 0

    assert get_codesign_provider(tenant_id="tenant_a").max_retries is None
    assert get_assistant_provider(tenant_id="tenant_a").max_retries is None
    assert get_evaluator_provider(tenant_id="tenant_a").max_retries is None


@pytest.mark.parametrize("get_provider", (get_assistant_provider, get_transcription_provider))
def test_zero_retry_assistant_provider_does_not_leak_through_tenant_cache(client, get_provider) -> None:
    zero_retry_assistant = get_provider(
        tenant_id="tenant_a",
        max_retries=0,
    )
    assert zero_retry_assistant.max_retries == 0

    assert get_provider(tenant_id="tenant_a").max_retries is None


def test_transcription_provider_cache_follows_tenant_provider_updates(client, admin_headers) -> None:
    response = client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={"ai_policy": {"model_provider": "smoke"}},
    )
    assert response.status_code == 200
    provider = get_transcription_provider(tenant_id="tenant_a")
    assert isinstance(provider, SmokeProvider)
    assert get_transcription_provider(tenant_id="tenant_a") is provider

    response = client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={"ai_policy": {"model_provider": "litellm"}},
    )
    assert response.status_code == 200
    replacement = get_transcription_provider(tenant_id="tenant_a")
    assert isinstance(replacement, LiteLLMProvider)
    assert replacement is not provider


@pytest.mark.parametrize(
    "get_provider",
    (get_codesign_provider, get_assistant_provider, get_evaluator_provider, get_transcription_provider),
)
def test_production_refuses_tenant_policy_smoke_provider(client, admin_headers, monkeypatch, get_provider) -> None:
    response = client.put("/v1/admin/tenant/config", headers=admin_headers, json={"ai_policy": {"model_provider": "smoke"}})
    assert response.status_code == 200
    invalidate_tenant_provider_cache("tenant_a")
    monkeypatch.setenv("AIW_RUNTIME_ENV", "production")
    monkeypatch.delenv("AIW_SYNTHETIC_STAGING", raising=False)

    with pytest.raises(RuntimeError, match="^provider_smoke_production_refused$"):
        get_provider(tenant_id="tenant_a")


@pytest.mark.parametrize("synthetic_staging", ("true", "1", "yes", "on", "TRUE", "On", None, "false"))
def test_boot_guard_and_provider_build_agree_on_production_smoke(
    client, admin_headers, monkeypatch, synthetic_staging
) -> None:
    response = client.put("/v1/admin/tenant/config", headers=admin_headers, json={"ai_policy": {"model_provider": "smoke"}})
    assert response.status_code == 200
    invalidate_tenant_provider_cache("tenant_a")
    monkeypatch.setenv("AIW_RUNTIME_ENV", "production")
    monkeypatch.setenv("AIW_DEPLOY_TIER", "dedicated")
    monkeypatch.setenv("AIW_MODEL_PROVIDER", "smoke")
    if synthetic_staging is None:
        monkeypatch.delenv("AIW_SYNTHETIC_STAGING", raising=False)
    else:
        monkeypatch.setenv("AIW_SYNTHETIC_STAGING", synthetic_staging)

    boot_refused = any("AIW_MODEL_PROVIDER=smoke in production mode" in f for f in collect_runtime_env_failures())
    try:
        build_refused = not isinstance(get_assistant_provider(tenant_id="tenant_a"), SmokeProvider)
    except RuntimeError as exc:
        assert str(exc) == "provider_smoke_production_refused"
        build_refused = True
    invalidate_tenant_provider_cache("tenant_a")

    assert build_refused is boot_refused
    assert boot_refused is (synthetic_staging in (None, "false"))


def test_warm_cache_follows_provider_change_without_invalidation(client, admin_headers, monkeypatch) -> None:
    """Another process's PUT does not clear this process's cache; the key must carry the provider."""
    invalidate_tenant_provider_cache("tenant_a")
    monkeypatch.setattr("app.providers.registry.invalidate_tenant_provider_cache", lambda tenant_id: None)
    assert isinstance(get_assistant_provider(tenant_id="tenant_a"), LiteLLMProvider)

    response = client.put("/v1/admin/tenant/config", headers=admin_headers, json={"ai_policy": {"model_provider": "smoke"}})
    assert response.status_code == 200

    assert isinstance(get_assistant_provider(tenant_id="tenant_a"), SmokeProvider)
    invalidate_tenant_provider_cache("tenant_a")


def test_generation_timeout_does_not_leak_through_tenant_cache(
    client,
    monkeypatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(
        settings,
        "provider_request_timeout_seconds",
        45.0,
    )
    invalidate_tenant_provider_cache("tenant_a")
    generation_codesign = get_codesign_provider(
        tenant_id="tenant_a",
        request_timeout_seconds=180.0,
    )
    plain_codesign = get_codesign_provider(tenant_id="tenant_a")

    assert generation_codesign is not plain_codesign
    assert generation_codesign._request_timeout_seconds == 180.0
    assert plain_codesign._request_timeout_seconds == 45.0
