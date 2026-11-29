"""Admin-only tenant config endpoints (Phase 1.6).

* ``GET /v1/admin/tenant/config`` — full tenant config.
* ``PUT /v1/admin/tenant/config`` — partial update; bumps ``config_version``,
  validates branding (no SVG, hex/HSL colors only, etc.), and emits an
  audit entry on the tenant chain.

Restricted to admin and hiring_manager roles. Reviewers can read settings
through other surfaces but cannot mutate tenant-wide configuration.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.security import UserContext
from app.api.deps import require_roles
from app.schemas.tenancy import TenantConfig, TenantConfigUpdateRequest
from app.services.tenant_config import (
    BrandingValidationError,
    ISOLATION_TIER_CHANGE_REFUSED,
    IsolationTierChangeRefusedError,
    update_tenant_config,
)
from app.repositories.tenant_config import (
    get_tenant_config,
)


router = APIRouter(prefix="/v1/admin/tenant", tags=["admin-tenant"])


@router.get("/config", response_model=TenantConfig)
def read_tenant_config(
    user: UserContext = Depends(require_roles("admin", "hiring_manager")),
) -> TenantConfig:
    return get_tenant_config(user.tenant_id)


@router.put("/config", response_model=TenantConfig)
def write_tenant_config(
    payload: TenantConfigUpdateRequest,
    user: UserContext = Depends(require_roles("admin")),
) -> TenantConfig:
    try:
        return update_tenant_config(user, payload)
    except IsolationTierChangeRefusedError as exc:
        code = ISOLATION_TIER_CHANGE_REFUSED
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"detail": code, "error_code": code}) from exc
    except BrandingValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
