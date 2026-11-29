from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
)
from app.schemas.common import organization_id_field


# Phase 1.6 — TenantConfig public/private split
# ----------------------------------------------------------------------------


class TenantBranding(BaseModel):
    display_name: str | None = None
    logo_url: str | None = None
    primary_color: str | None = None
    accent_color: str | None = None
    terminology_overrides: dict[str, str] = Field(default_factory=dict)


TENANT_AI_POLICY_INVALID = "tenant_ai_policy_invalid"


class TenantAIPolicyInvalidError(RuntimeError):
    """A stored ai_policy fails TenantAIPolicy.

    The message names the tenant, the declared keys that failed and a count of unknown keys.
    It never holds a stored value or an unknown key name, which are stored text.
    """


# Same values as litellm_provider.ReasoningEffort; schemas do not import the provider layer.
TenantReasoningEffort = Literal["low", "medium", "high", "xhigh"]


class TenantAIPolicy(BaseModel):
    """The contract for ``tenant_configs.ai_policy``: only the keys the provider resolver reads.

    Each key is optional; an unset key falls back to the environment default.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    model_provider: Literal["litellm", "smoke"] | None = None
    model_id: str | None = Field(default=None, max_length=200)
    reasoning_effort: TenantReasoningEffort | None = None
    thinking_budget_tokens: int | None = Field(default=None, gt=0, le=128_000)

    @field_validator("model_id")
    @classmethod
    def _model_id_is_not_blank(cls, value: str | None) -> str | None:
        # The provider trims model_id and picks its default when the result is empty.
        if value is not None and not value.strip():
            raise ValueError("model_id_blank")
        return value


class TenantPublicProfile(BaseModel):
    """Candidate-readable subset of tenant config — never includes secrets.

    Returned by ``GET /v1/tenant/public-profile``. The endpoint is
    authenticated but not role-gated; candidate flows consume it for
    branding only.
    """

    tenant_id: str = organization_id_field()
    display_name: str
    branding: TenantBranding = Field(default_factory=TenantBranding)


class TenantConfig(BaseModel):
    """Full tenant config — admin-only. Returned by GET ``/v1/admin/tenant/config``."""

    tenant_id: str = organization_id_field()
    config_version: int
    schema_version: str
    status: Literal["draft", "active", "archived"]
    isolation_tier: Literal["shared", "isolated_data", "dedicated"]
    data_residency: Literal["us", "eu", "other"]
    branding: TenantBranding
    ai_policy: dict[str, Any]
    review_policy: dict[str, Any]
    sso_config: dict[str, Any]
    integration_config: dict[str, Any]
    portal_features: list[str] = Field(default_factory=lambda: ["dashboard", "team"])
    updated_by_user_id: str | None
    created_at: datetime
    updated_at: datetime
    published_at: datetime | None

    @field_validator("ai_policy", mode="before")
    @classmethod
    def _ai_policy_is_an_object(cls, value: object, info: ValidationInfo) -> object:
        # Every reader of the row builds this model. A pydantic error here would carry the stored value.
        if not isinstance(value, dict):
            tenant_id = info.data.get("tenant_id")
            raise TenantAIPolicyInvalidError(f"{TENANT_AI_POLICY_INVALID}:{tenant_id}:not_an_object")
        return value


class TenantConfigUpdateRequest(BaseModel):
    """Partial-update payload for ``PUT /v1/admin/tenant/config``.

    Only the fields the caller explicitly sets are mutated. Branding and
    JSON sub-objects are merged shallowly: keys present in the request
    overwrite existing values; keys not present are preserved.
    """

    model_config = ConfigDict(extra="forbid")

    status: Literal["draft", "active", "archived"] | None = None
    isolation_tier: Literal["shared", "isolated_data", "dedicated"] | None = None
    data_residency: Literal["us", "eu", "other"] | None = None
    branding: TenantBranding | None = None
    ai_policy: TenantAIPolicy | None = None
    review_policy: dict[str, Any] | None = None
    sso_config: dict[str, Any] | None = None
    integration_config: dict[str, Any] | None = None
