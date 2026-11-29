from __future__ import annotations

from collections import OrderedDict
from threading import RLock
from time import monotonic
from fastapi import HTTPException
from sqlalchemy import select
from app.models.organizations import TenantConfigModel


def require_shared_tier(db, organization_id, *, write=False):
    query = select(TenantConfigModel.isolation_tier).where(TenantConfigModel.tenant_id == organization_id)
    if write:
        query = query.with_for_update(read=True)
    tier = db.scalar(query)
    if tier is None:
        raise HTTPException(503, "Organization configuration is unavailable")
    if tier != "shared":
        raise HTTPException(409, {
            "error_code": "isolated_tenant_unsupported",
            "detail": "This operation requires a shared-tier organization. Contact the platform operator.",
        })


ISOLATION_TIER_TTL_SECONDS = 30
_isolation_tiers: OrderedDict[str, tuple[float, str]] = OrderedDict()
_isolation_tier_lock = RLock()
_isolation_tier_generations: dict[str, int] = {}


def clear_tenant_isolation_cache(tenant_id: str | None = None) -> None:
    with _isolation_tier_lock:
        if tenant_id is None:
            _isolation_tiers.clear()
            for key in _isolation_tier_generations:
                _isolation_tier_generations[key] += 1
        else:
            _isolation_tiers.pop(tenant_id, None)
            _isolation_tier_generations[tenant_id] = _isolation_tier_generations.get(tenant_id, 0) + 1


def get_tenant_isolation_tier(tenant_id: str) -> str:
    with _isolation_tier_lock:
        now = monotonic()
        cached = _isolation_tiers.get(tenant_id)
        if cached is not None and now < cached[0]:
            _isolation_tiers.move_to_end(tenant_id)
            return cached[1]
        generation = _isolation_tier_generations.setdefault(tenant_id, 0)
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.organizations import TenantConfigModel

    # Pool waits must not block cached routes or reads for other tenants.
    with SessionLocal() as db:
        tier = db.scalar(select(TenantConfigModel.isolation_tier).where(TenantConfigModel.tenant_id == tenant_id))
    if tier is None:
        raise TenantConfigMissingError(f"tenant_config_missing:{tenant_id}")
    with _isolation_tier_lock:
        # An invalidation during the query makes this result ineligible to cache.
        if generation == _isolation_tier_generations[tenant_id]:
            if len(_isolation_tiers) >= 1024:
                _isolation_tiers.popitem(last=False)
            _isolation_tiers[tenant_id] = (now + ISOLATION_TIER_TTL_SECONDS, tier)
    return tier


class TenantConfigMissingError(RuntimeError):
    """Raised when a provisioned tenant has no runtime configuration."""
