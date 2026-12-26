import pytest

from app.core.config import get_settings
from app.providers.registry import invalidate_tenant_provider_cache


@pytest.fixture(autouse=True)
def _isolate_candidate_workspace_provider_cache(litellm_mocks, monkeypatch):
    # Most tests in this module exercise the patch compiler and replay path.
    # Pin that model explicitly now that the runtime assistant default uses edit/write.
    monkeypatch.setattr(get_settings(), "model_assistant", "gpt-5.3-codex")
    invalidate_tenant_provider_cache("tenant_a")
    yield
    invalidate_tenant_provider_cache("tenant_a")
