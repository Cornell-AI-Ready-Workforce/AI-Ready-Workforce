"""Public-profile endpoint for the current tenant.

Phase 1.6: returns a candidate-readable subset of tenant config (display
name and branding). Available to any authenticated
user — staff, candidates, or developers — so candidate flows can render
tenant-specific branding without seeing AI policy or SSO config.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Response

from app.core.security import UserContext, get_user_context
from app.schemas.tenancy import TenantPublicProfile
from app.services.tenant_config import get_public_profile


router = APIRouter(prefix="/v1/tenant", tags=["tenant"])


@router.get("/by-slug/{org_slug}", status_code=204, responses={404: {"description": "Organization not found"}})
def check_organization_slug(
    org_slug: Annotated[str, Path(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=63)],
) -> Response:
    """Check public host existence without exposing tenant data or granting access."""
    from app.db.session import SessionLocal
    from app.services.org_portal import organization_by_slug

    with SessionLocal() as db:
        organization_by_slug(db, org_slug)
    return Response(status_code=204)


@router.get("/public-profile", response_model=TenantPublicProfile)
def read_public_profile(user: UserContext = Depends(get_user_context)) -> TenantPublicProfile:
    return get_public_profile(user.tenant_id)
