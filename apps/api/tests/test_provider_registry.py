import pytest

from app.core.config import get_settings
from app.providers.registry import (
    get_codesign_provider,
    invalidate_tenant_provider_cache,
)


@pytest.fixture(autouse=True)
def _isolate_tenant_provider_cache():
    invalidate_tenant_provider_cache("tenant_a")
    yield
    invalidate_tenant_provider_cache("tenant_a")


def _tenant_codesign_provider():
    invalidate_tenant_provider_cache("tenant_a")
    return get_codesign_provider(tenant_id="tenant_a")


def test_unknown_provider_has_no_fallback(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "model_provider", "unsupported-provider")

    with pytest.raises(RuntimeError, match="unsupported_model_provider"):
        _tenant_codesign_provider()
