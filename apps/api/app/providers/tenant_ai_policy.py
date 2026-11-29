"""Per-tenant AI provider resolver (Phase 2B.3).

Reads ``tenant_config.ai_policy`` and falls back to ``Settings`` env
defaults. Returns a frozen ``ResolvedAIPolicy`` consumed by
``providers/registry.py`` when constructing a tenant-scoped provider.

The resolver is the single place that knows how to merge env-driven
defaults with tenant overrides. ``providers/registry.py`` consumes its
output without having to look at tenant_config itself; this keeps the
provider-construction code testable without monkeypatching the config
service.

Design notes:

* Every override is optional — a tenant can override one field without
  having to set the others. Missing fields fall back to env defaults.
* ``is_tenant_override`` flag tells the caller (and audit logs) whether
  any tenant-specific routing was applied. Useful for cost attribution
  dashboards and per-tenant rate-limit hooks.
* The resolver does **not** return secrets (API keys, etc.). Those
  remain env-driven; ``ai_policy`` only controls routing + identity.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import ValidationError

from app.core.config import get_settings
from app.repositories.tenant_config import get_tenant_config
from app.schemas.tenancy import TENANT_AI_POLICY_INVALID, TenantAIPolicy, TenantAIPolicyInvalidError


@dataclass(frozen=True)
class ResolvedAIPolicy:
    """Tenant-merged AI provider configuration."""

    tenant_id: str
    model_provider: str
    model_id: str | None
    reasoning_effort: str | None
    thinking_budget_tokens: int | None
    is_tenant_override: bool


# scripts/prompt_lab/runtime.py imports this from the tree it loads.
def _coerce_int(value: object) -> int | None:
    if isinstance(value, bool):
        # Pydantic dump can stringify bools → guard explicitly.
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def resolve_ai_policy(tenant_id: str) -> ResolvedAIPolicy:
    """Return the effective AI policy for ``tenant_id``.

    Reads ``tenant_config.ai_policy`` (TENANT_OWNED, requires the caller
    to be running with the tenant's principal context set) through
    ``TenantAIPolicy``. Each unset field falls back to the env-driven
    Settings default. A stored value that fails the model raises
    ``TenantAIPolicyInvalidError``; it never falls back.
    """
    settings = get_settings()
    config = get_tenant_config(tenant_id)
    detail = None
    try:
        policy = TenantAIPolicy.model_validate(config.ai_policy)
    except ValidationError as exc:
        # TenantConfig refuses a non-object, so each error names a top-level key. An unknown key name
        # is stored text: only declared keys are named, unknown keys are counted.
        failed = {str(error["loc"][0]) for error in exc.errors(include_input=False)}
        keys = sorted(failed & TenantAIPolicy.model_fields.keys())
        detail = f"keys={','.join(keys)};unknown_keys={len(failed) - len(keys)}"
    if detail is not None:
        # Raised after the handler, so neither __cause__ nor __context__ holds the validation error and its values.
        raise TenantAIPolicyInvalidError(f"{TENANT_AI_POLICY_INVALID}:{tenant_id}:{detail}")

    return ResolvedAIPolicy(
        tenant_id=tenant_id,
        model_provider=policy.model_provider or settings.model_provider,
        model_id=policy.model_id,
        reasoning_effort=policy.reasoning_effort,
        thinking_budget_tokens=policy.thinking_budget_tokens,
        is_tenant_override=bool(policy.model_dump(exclude_none=True)),
    )
