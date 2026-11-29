"""Provider registry with per-tenant resolution and caching (Phase 2B.3).

All four getters require a ``tenant_id`` kwarg. The agent getters
(``get_codesign_provider``, ``get_assistant_provider``, ``get_evaluator_provider``)
use ``providers/tenant_ai_policy`` to resolve ``tenant_config.ai_policy``;
explicit caller kwargs (``model_override``, ``reasoning_effort``,
``thinking_budget_tokens``) take precedence over the tenant policy.
``get_transcription_provider`` takes only ``model_provider`` from that policy
and pins ``TRANSCRIPTION_MODEL_ID`` with no reasoning effort or thinking budget.

Per-tenant providers are cached on a (tenant_id, agent_type, model_provider,
kwargs) key. ``services/tenant_config.update_tenant_config`` invokes
``invalidate_tenant_provider_cache(tenant_id)`` after every PUT so the
next request rebuilds with fresh policy.
"""

from __future__ import annotations

from threading import Lock
from typing import Literal, cast

from app.core.runtime_guard import smoke_provider_refused
from app.providers.contracts import CoDesignProvider, AssistantProvider, EvaluatorProvider
from app.providers.litellm_provider import LiteLLMProvider
from app.providers.model_catalog import TRANSCRIPTION_MODEL_ID
from app.providers.smoke_provider import SmokeProvider


_AgentType = Literal["codesign", "assistant", "evaluator"]


_ProviderCacheKey = tuple[
    str,
    str,
    str,
    str | None,
    str | None,
    int | None,
    int | None,
    float | None,
]
_provider_cache: dict[_ProviderCacheKey, object] = {}
_cache_lock = Lock()


def invalidate_tenant_provider_cache(tenant_id: str) -> None:
    """Drop every cached provider for this tenant.

    Called from ``services/tenant_config.update_tenant_config`` so a PUT
    that mutates ``ai_policy`` takes effect on the next request without
    stale-cache risk.
    """
    with _cache_lock:
        keys = [k for k in _provider_cache if k[0] == tenant_id]
        for k in keys:
            _provider_cache.pop(k, None)


def _resolve_kwargs(
    *,
    tenant_id: str,
    model_override: str | None,
    reasoning_effort: str | None,
    thinking_budget_tokens: int | None,
) -> tuple[str, str | None, str | None, int | None]:
    """Merge per-tenant ai_policy with explicit caller kwargs.

    Caller-supplied kwargs always win — that preserves the existing
    contract for places that pass an explicit override (e.g. assistant
    request body with ``model_override`` set by the candidate).
    """
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise ValueError("provider_tenant_id_required")

    # Local import: tenant_ai_policy depends on tenant_config which
    # depends on the SQL store; importing at module load risks a cycle.
    from app.providers.tenant_ai_policy import resolve_ai_policy

    policy = resolve_ai_policy(tenant_id)
    return (
        policy.model_provider,
        model_override or policy.model_id,
        reasoning_effort or policy.reasoning_effort,
        thinking_budget_tokens
        if thinking_budget_tokens is not None
        else policy.thinking_budget_tokens,
    )


def _build_provider(
    *,
    agent_type: _AgentType,
    model_provider: str,
    model_override: str | None,
    reasoning_effort: str | None,
    thinking_budget_tokens: int | None,
    max_retries: int | None,
    request_timeout_seconds: float | None,
) -> CoDesignProvider | AssistantProvider | EvaluatorProvider:
    if model_provider == "litellm":
        return LiteLLMProvider(
            agent_type=agent_type,
            model_override=model_override,
            reasoning_effort=reasoning_effort,
            thinking_budget_tokens=thinking_budget_tokens,
            max_retries=max_retries,
            request_timeout_seconds=request_timeout_seconds,
        )
    if model_provider == "smoke":
        # A tenant ai_policy can name smoke, so every build applies the boot rule to the resolved provider.
        if smoke_provider_refused():
            raise RuntimeError("provider_smoke_production_refused")
        return SmokeProvider(agent_type=agent_type)
    raise RuntimeError(f"unsupported_model_provider: {model_provider!r}")


def _provider_instance(
    *,
    tenant_id: str,
    agent_type: _AgentType,
    model_override: str | None = None,
    reasoning_effort: str | None = None,
    thinking_budget_tokens: int | None = None,
    max_retries: int | None = None,
    request_timeout_seconds: float | None = None,
) -> CoDesignProvider | AssistantProvider | EvaluatorProvider:
    resolved_provider, resolved_model, resolved_effort, resolved_budget = _resolve_kwargs(
        tenant_id=tenant_id,
        model_override=model_override,
        reasoning_effort=reasoning_effort,
        thinking_budget_tokens=thinking_budget_tokens,
    )
    return _cached_provider_instance(
        tenant_id=tenant_id,
        agent_type=agent_type,
        model_provider=resolved_provider,
        model_override=resolved_model,
        reasoning_effort=resolved_effort,
        thinking_budget_tokens=resolved_budget,
        max_retries=max_retries,
        request_timeout_seconds=request_timeout_seconds,
    )


def _cached_provider_instance(
    *,
    tenant_id: str,
    agent_type: _AgentType,
    model_provider: str,
    model_override: str | None,
    reasoning_effort: str | None,
    thinking_budget_tokens: int | None,
    max_retries: int | None,
    request_timeout_seconds: float | None,
) -> CoDesignProvider | AssistantProvider | EvaluatorProvider:
    key: _ProviderCacheKey = (
        tenant_id,
        agent_type,
        model_provider,
        model_override,
        reasoning_effort,
        thinking_budget_tokens,
        max_retries,
        request_timeout_seconds,
    )
    with _cache_lock:
        cached = _provider_cache.get(key)
    if cached is not None:
        return cast(CoDesignProvider | AssistantProvider | EvaluatorProvider, cached)

    instance = _build_provider(
        agent_type=agent_type,
        model_provider=model_provider,
        model_override=model_override,
        reasoning_effort=reasoning_effort,
        thinking_budget_tokens=thinking_budget_tokens,
        max_retries=max_retries,
        request_timeout_seconds=request_timeout_seconds,
    )
    with _cache_lock:
        existing = _provider_cache.get(key)
        if existing is not None:
            return cast(CoDesignProvider | AssistantProvider | EvaluatorProvider, existing)
        _provider_cache[key] = instance
    return instance


def get_codesign_provider(
    *,
    tenant_id: str,
    model_override: str | None = None,
    reasoning_effort: str | None = None,
    thinking_budget_tokens: int | None = None,
    max_retries: int | None = None,
    request_timeout_seconds: float | None = None,
) -> CoDesignProvider:
    return cast(
        CoDesignProvider,
        _provider_instance(
            tenant_id=tenant_id,
            agent_type="codesign",
            model_override=model_override,
            reasoning_effort=reasoning_effort,
            thinking_budget_tokens=thinking_budget_tokens,
            max_retries=max_retries,
            request_timeout_seconds=request_timeout_seconds,
        ),
    )


def get_assistant_provider(
    *,
    tenant_id: str,
    model_override: str | None = None,
    reasoning_effort: str | None = None,
    thinking_budget_tokens: int | None = None,
    max_retries: int | None = None,
    request_timeout_seconds: float | None = None,
) -> AssistantProvider:
    return cast(
        AssistantProvider,
        _provider_instance(
            tenant_id=tenant_id,
            agent_type="assistant",
            model_override=model_override,
            reasoning_effort=reasoning_effort,
            thinking_budget_tokens=thinking_budget_tokens,
            max_retries=max_retries,
            request_timeout_seconds=request_timeout_seconds,
        ),
    )


def get_transcription_provider(
    *,
    tenant_id: str,
    max_retries: int | None = None,
) -> AssistantProvider:
    model_provider, _, _, _ = _resolve_kwargs(
        tenant_id=tenant_id,
        model_override=None,
        reasoning_effort=None,
        thinking_budget_tokens=None,
    )
    return cast(
        AssistantProvider,
        _cached_provider_instance(
            tenant_id=tenant_id,
            agent_type="assistant",
            model_provider=model_provider,
            model_override=TRANSCRIPTION_MODEL_ID,
            reasoning_effort=None,
            thinking_budget_tokens=None,
            max_retries=max_retries,
            request_timeout_seconds=None,
        ),
    )


def get_evaluator_provider(
    *,
    tenant_id: str,
    model_override: str | None = None,
    reasoning_effort: str | None = None,
    thinking_budget_tokens: int | None = None,
    max_retries: int | None = None,
) -> EvaluatorProvider:
    return cast(
        EvaluatorProvider,
        _provider_instance(
            tenant_id=tenant_id,
            agent_type="evaluator",
            model_override=model_override,
            reasoning_effort=reasoning_effort,
            thinking_budget_tokens=thinking_budget_tokens,
            max_retries=max_retries,
        ),
    )
