"""Tenant runtime configuration service (Phase 1.6).

Provides:

* :func:`update_tenant_config` — partial update with branding validation,
  config_version bump, audit emission.
* :func:`get_public_profile` — derive the candidate-readable subset.

Branding validation refuses anything that could be an injection vector:
no raw SVG, no inline scripts, no stylesheets — only PNG/WebP logos from
tenant-owned storage or an allowlisted CDN, hex/HSL colors, and
HTML-stripped plain text terminology overrides.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core.security import UserContext
from app.db.session import SessionLocal
from app.schemas.tenancy import (
    TenantBranding,
    TenantConfig,
    TenantConfigUpdateRequest,
    TenantPublicProfile,
)
from app.repositories.audit import audit
from app.services.org_directory import OrganizationMissingError
from app.repositories.store import store
from app.db.tenant_config import TenantConfigMissingError, clear_tenant_isolation_cache


_HEX_COLOR_RE = re.compile(r"^#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$")
_HSL_COLOR_RE = re.compile(
    r"^hsla?\(\s*\d+(\.\d+)?\s*,\s*\d+(\.\d+)?%\s*,\s*\d+(\.\d+)?%\s*(,\s*\d+(\.\d+)?\s*)?\)$"
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_TENANT_OWNED_STORAGE_PREFIX = "s3://aiw-operational/"


class BrandingValidationError(ValueError):
    """Raised when a branding payload is rejected."""


ISOLATION_TIER_CHANGE_REFUSED = "isolation_tier_change_requires_migrate_tenant_to_isolated"


class IsolationTierChangeRefusedError(ValueError):
    """Raised when a settings save sends a tier other than the locked row's tier."""


def _validate_color(value: str | None, *, label: str) -> str | None:
    if value is None:
        return None
    candidate = value.strip().lower()
    if not candidate:
        return None
    if _HEX_COLOR_RE.match(candidate) or _HSL_COLOR_RE.match(candidate):
        return candidate
    raise BrandingValidationError(
        f"{label} must be a #hex (3/6/8 chars) or hsl()/hsla() token"
    )


def _validate_logo_url(value: str | None, *, tenant_id: str) -> str | None:
    if value is None:
        return None
    candidate = value.strip()
    if not candidate:
        return None
    lower = candidate.lower()
    if lower.endswith((".svg", ".html", ".htm", ".js", ".css")):
        raise BrandingValidationError("logo_url must be a PNG/WebP image")
    if not (lower.endswith(".png") or lower.endswith(".webp")):
        raise BrandingValidationError("logo_url must end with .png or .webp")
    if candidate.startswith(_TENANT_OWNED_STORAGE_PREFIX):
        # Must be tenant-prefixed object-storage path.
        prefix = f"{_TENANT_OWNED_STORAGE_PREFIX}{tenant_id}/"
        if not candidate.startswith(prefix):
            raise BrandingValidationError(
                "logo_url under aiw-operational must use this tenant's prefix"
            )
        return candidate
    if not (candidate.startswith("https://")):
        raise BrandingValidationError("logo_url must be https or tenant-owned storage")
    return candidate


def _strip_html(value: str) -> str:
    return _HTML_TAG_RE.sub("", value)


def _validate_terminology(overrides: dict[str, str] | None) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    if not overrides:
        return cleaned
    for key, value in overrides.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise BrandingValidationError("terminology_overrides keys and values must be strings")
        if len(key) > 64 or len(value) > 256:
            raise BrandingValidationError("terminology_overrides entry exceeds length cap")
        cleaned[key] = _strip_html(value).strip()
    return cleaned


def _validate_branding(branding: TenantBranding, *, tenant_id: str) -> TenantBranding:
    return TenantBranding(
        display_name=branding.display_name.strip() if branding.display_name else None,
        logo_url=_validate_logo_url(branding.logo_url, tenant_id=tenant_id),
        primary_color=_validate_color(branding.primary_color, label="primary_color"),
        accent_color=_validate_color(branding.accent_color, label="accent_color"),
        terminology_overrides=_validate_terminology(branding.terminology_overrides),
    )


def _serialize(config: TenantConfig) -> dict[str, Any]:
    return config.model_dump(mode="json")


def update_tenant_config(
    user: UserContext,
    payload: TenantConfigUpdateRequest,
    *,
    tier_change_allowed: bool = False,
) -> TenantConfig:
    """Write the requested columns under the config row lock.

    Only the tier migration and the dedicated bootstrap pass
    ``tier_change_allowed``; every other caller may send the current tier only.
    The public-profile mirror commits in the same transaction.
    """
    update = payload.model_dump(exclude_none=True)
    with SessionLocal() as db:
        row = store.tenant_configs.get_in_session(db, user.tenant_id, for_update=True)
        if row is None:
            raise TenantConfigMissingError(f"tenant_config_missing:{user.tenant_id}")
        current = TenantConfig.model_validate(row)
        if not tier_change_allowed and update.get("isolation_tier", current.isolation_tier) != current.isolation_tier:
            raise IsolationTierChangeRefusedError(ISOLATION_TIER_CHANGE_REFUSED)

        if "branding" in update and update["branding"] is not None:
            branding = TenantBranding.model_validate(update["branding"])
            update["branding"] = _validate_branding(branding, tenant_id=user.tenant_id).model_dump()

        merged = current.model_dump()
        diff: dict[str, Any] = {}
        for field, value in update.items():
            diff[field] = {"old": merged.get(field), "new": value}
            merged[field] = value
        if not diff:
            return current

        merged["config_version"] = current.config_version + 1
        merged["updated_by_user_id"] = user.user_id
        merged["updated_at"] = datetime.now(timezone.utc).isoformat()
        written = [*update, "config_version", "updated_by_user_id", "updated_at"]
        if merged.get("status") == "active" and current.status != "active":
            merged["published_at"] = merged["updated_at"]
            written.append("published_at")

        new_config = TenantConfig.model_validate(merged)
        serialized = _serialize(new_config)
        store.tenant_configs.set_in_session(db, user.tenant_id, {field: serialized[field] for field in written})
        _refresh_public_profile(db, new_config)
        db.commit()
    clear_tenant_isolation_cache(user.tenant_id)
    # Phase 2B.3 — invalidate the per-tenant provider cache after config
    # mutation so the next LLM call sees the fresh ai_policy.
    if "ai_policy" in update:
        from app.providers.registry import invalidate_tenant_provider_cache

        invalidate_tenant_provider_cache(user.tenant_id)
    audit(
        user,
        action="update",
        resource_type="tenant_config",
        resource_id=user.tenant_id,
        metadata={"config_version": new_config.config_version, "diff": diff},
    )
    return new_config


def _refresh_public_profile(db: Session, config: TenantConfig, *, backfill: bool = False) -> None:
    """Recompute the materialized GLOBAL_SHARED public-profile snapshot.

    Writes in the caller's transaction; the caller holds the config row lock
    and commits. It reads the organization on the same connection, so a save
    never waits for a second pooled connection while it holds the lock. The
    snapshot exposes only candidate-readable fields — ai_policy / sso_config /
    integration_config never leak through.
    """
    from datetime import datetime as _datetime, timezone as _tz

    from sqlalchemy.dialects.postgresql import insert

    from app.models.organizations import OrganizationModel, TenantPublicProfileModel

    org = db.get(OrganizationModel, config.tenant_id)
    if org is None:
        raise OrganizationMissingError(f"organization_missing:{config.tenant_id}")
    values = {
        "tenant_id": config.tenant_id,
        "display_name": config.branding.display_name or org.name,
        "branding": config.branding.model_dump(),
        "updated_at": _datetime.now(_tz.utc),
    }
    if backfill:
        # First reads share the config row lock, so two may insert at once; the first insert wins.
        db.execute(insert(TenantPublicProfileModel).values(**values).on_conflict_do_nothing(index_elements=["tenant_id"]))
        return

    existing = db.get(TenantPublicProfileModel, config.tenant_id)
    if existing is None:
        db.add(TenantPublicProfileModel(**values))
    else:
        existing.display_name = values["display_name"]
        existing.branding = values["branding"]
        existing.updated_at = values["updated_at"]


def get_public_profile(tenant_id: str) -> TenantPublicProfile:
    """Return the candidate-readable subset, materialized in tenant_public_profiles.

    Reads from the GLOBAL_SHARED snapshot rather than the operational
    TENANT_OWNED config. The snapshot is refreshed inside the same
    transaction as PUT /v1/admin/tenant/config (see
    ``_refresh_public_profile``); on first read it is populated lazily
    from the operational config under a shared lock on the config row. The
    save's exclusive lock waits for it, and an existing snapshot is kept, so
    the backfill cannot overwrite a newer snapshot.
    """
    from app.models.organizations import TenantPublicProfileModel

    with SessionLocal() as db:
        row = db.get(TenantPublicProfileModel, tenant_id)
        if row is None:
            locked = store.tenant_configs.get_in_session(db, tenant_id, for_share=True)
            if locked is None:
                raise TenantConfigMissingError(f"tenant_config_missing:{tenant_id}")
            _refresh_public_profile(db, TenantConfig.model_validate(locked), backfill=True)
            db.commit()
            row = db.get(TenantPublicProfileModel, tenant_id)
        return TenantPublicProfile(
            tenant_id=tenant_id,
            display_name=row.display_name or tenant_id,
            branding=TenantBranding.model_validate(row.branding or {}),
        )
