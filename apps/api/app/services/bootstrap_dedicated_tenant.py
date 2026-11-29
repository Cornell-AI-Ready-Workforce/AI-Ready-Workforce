"""Phase 3 — single-tenant bootstrap for dedicated deployments.

A dedicated deploy serves exactly one organization. On first boot,
this service idempotently seeds:

* The :class:`OrganizationModel` row keyed on the dedicated tenant id
  (matching ``AIW_DEDICATED_TENANT_ID``).
* The :class:`TenantConfigModel` with ``isolation_tier='dedicated'``
  and the configured branding display name.

The CLI shim lives in
``apps/api/scripts/bootstrap_dedicated_tenant.py``; this module holds
the logic so the API process can also call it from a startup hook
when ``AIW_DEPLOY_TIER=dedicated``.
"""

from __future__ import annotations

from app.core.principal_context import PrincipalContext, with_principal
from app.core.security import UserContext
from app.schemas.tenancy import (
    TenantConfigUpdateRequest,
)
from app.services.org_directory import ensure_dedicated_organization
from app.repositories.tenant_config import (
    get_tenant_config,
)
from app.services.tenant_config import (
    update_tenant_config,
)


class DedicatedTenantBootstrapError(RuntimeError):
    """Raised when the dedicated tenant cannot be bootstrapped."""


def bootstrap_dedicated_tenant(
    *,
    tenant_id: str,
    slug: str,
    display_name: str,
) -> None:
    """Seed the single-tenant org + config for a dedicated deploy.

    Idempotent: running on a fully-seeded deploy is a no-op. Safe to
    invoke from a startup hook.
    """
    if not tenant_id or not slug or not display_name:
        raise DedicatedTenantBootstrapError(
            "tenant_id, slug, and display_name are all required"
        )

    principal = PrincipalContext(
        tenant_id=tenant_id,
        user_id="dedicated_bootstrap",
        actor_type="dev_bootstrap",
        roles=("admin",),
    )
    with with_principal(principal):
        ensure_dedicated_organization(
            tenant_id,
            slug=slug,
            name=display_name,
        )
        current = get_tenant_config(tenant_id)

        update_payload: dict = {}
        if current.isolation_tier != "dedicated":
            update_payload["isolation_tier"] = "dedicated"
        if current.branding.display_name != display_name:
            update_payload["branding"] = current.branding.model_copy(
                update={"display_name": display_name}
            )

        if not update_payload:
            return

        bootstrap_user = UserContext(
            user_id="dedicated_bootstrap",
            organization_id=tenant_id,
            role="admin",
            org_slug=slug,
        )
        update_tenant_config(
            bootstrap_user,
            TenantConfigUpdateRequest(**update_payload),
            tier_change_allowed=True,
        )
