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


@pytest.fixture
def docker_executor_backend(monkeypatch):
    """Pin the docker backend so the offered tool set includes shell.

    Patches the cached Settings instance in place: rebuilding it via
    cache_clear would re-read the litellm-contaminated process env and
    flip unrelated defaults (see litellm dotenv gotcha).
    """
    monkeypatch.setenv("AIW_SESSION_EXECUTOR_BACKEND", "docker")
    monkeypatch.setattr(get_settings(), "session_executor_backend", "docker")
