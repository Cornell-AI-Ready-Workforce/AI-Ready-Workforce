"""Phase 2B.3 — per-tenant AI provider resolver.

Reads tenant_config.ai_policy and falls back to env defaults. Output is
the data structure ``registry.get_*_provider`` consumes when constructing
a tenant-scoped provider.
"""

from __future__ import annotations

from app.services.org_directory import ensure_organization
from app.providers.tenant_ai_policy import resolve_ai_policy


def test_resolver_returns_env_defaults_when_no_tenant_override(client) -> None:
    """A tenant with no ai_policy override → resolver returns env defaults."""
    resolved = resolve_ai_policy("tenant_a")
    assert resolved.model_provider == "litellm"  # from .env / Settings default
    assert resolved.model_id is None
    assert resolved.reasoning_effort is None
    assert resolved.thinking_budget_tokens is None
    assert resolved.tenant_id == "tenant_a"
    assert resolved.is_tenant_override is False


def test_resolver_returns_tenant_override_when_ai_policy_set(client, admin_headers) -> None:
    """When tenant_config.ai_policy is set, the resolver picks each field up."""
    response = client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={
            "ai_policy": {
                "model_provider": "litellm",
                "model_id": "anthropic/claude-opus-4-6",
                "reasoning_effort": "high",
            }
        },
    )
    assert response.status_code == 200

    resolved = resolve_ai_policy("tenant_a")
    assert resolved.model_id == "anthropic/claude-opus-4-6"
    assert resolved.reasoning_effort == "high"
    assert resolved.is_tenant_override is True


def test_resolver_distinguishes_tenants(client, admin_headers) -> None:
    """Two tenants with different ai_policy → different ResolvedAIPolicy."""
    from tests_tenancy_postgres.staff_identity import provisioned_access_token

    # Tenant A — explicit override.
    client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={"ai_policy": {"model_id": "openai/gpt-5-mini"}},
    )

    # Tenant B — no override (uses env default).
    ensure_organization("tenant_b")
    b_token = provisioned_access_token(role="admin", user_id="admin_b", tenant_id="tenant_b").access_token
    b_headers = {"Authorization": f"Bearer {b_token}"}
    client.put(
        "/v1/admin/tenant/config",
        headers=b_headers,
        json={"ai_policy": {"model_id": "anthropic/claude-opus-4-6"}},
    )

    a = resolve_ai_policy("tenant_a")
    b = resolve_ai_policy("tenant_b")
    assert a.model_id == "openai/gpt-5-mini"
    assert b.model_id == "anthropic/claude-opus-4-6"
    assert a != b
