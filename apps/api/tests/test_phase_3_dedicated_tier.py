"""Phase 3 — dedicated-deployment tier prep.

A dedicated deploy serves exactly one organization. The codebase is the
same as the shared platform; only the infra differs (separate
``apps/api`` + ``apps/app`` + Postgres in the customer's region/VPC,
``AIW_DEPLOY_TIER=dedicated``, ``AIW_DEDICATED_TENANT_ID``
seeded from .env).

This test file covers:

* The router treats ``isolation_tier='dedicated'`` as "use the platform
  engine" (since the entire deploy IS the tenant's data plane).
* The new ``GET /v1/meta/tier-status`` endpoint reports the configured
  tier, dedicated tenant id (when applicable), and a summary of
  isolated tenants — useful for ops smoke checks.
* The ``bootstrap_dedicated_tenant`` service idempotently seeds the
  organization + tenant config + admin policy on first boot.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.security import UserContext
from app.db.router import (
    clear_engine_cache,
    get_engine_for_tenant,
)
from app.db.session import engine as shared_engine
from app.schemas.tenancy import TenantConfigUpdateRequest
from app.services.bootstrap_dedicated_tenant import (
    DedicatedTenantBootstrapError,
    bootstrap_dedicated_tenant,
)
from app.repositories.store import store
from app.repositories.tenant_config import (
    get_tenant_config,
)
from app.services.tenant_config import (
    update_tenant_config,
)


def _admin(tenant_id: str = "tenant_a") -> UserContext:
    return UserContext(
        user_id=f"admin_{tenant_id}",
        organization_id=tenant_id,
        role="admin",
        org_slug=tenant_id.replace("_", "-"),
    )


# ---------------------------------------------------------------------------
# Router treats 'dedicated' the same as 'shared' (uses platform engine)
# ---------------------------------------------------------------------------


def test_dedicated_tier_uses_shared_engine(client) -> None:
    clear_engine_cache()
    update_tenant_config(
        _admin("tenant_a"),
        TenantConfigUpdateRequest(isolation_tier="dedicated"),
        tier_change_allowed=True,
    )
    engine = get_engine_for_tenant("tenant_a")
    assert engine is shared_engine


# ---------------------------------------------------------------------------
# /v1/meta/tier-status endpoint
# ---------------------------------------------------------------------------


def test_tier_status_reports_shared_by_default(client) -> None:
    resp = client.get("/v1/meta/tier-status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["deploy_tier"] == "shared"
    assert body["dedicated_tenant_id"] is None


def test_tier_status_reports_dedicated_when_env_set(client, monkeypatch) -> None:
    monkeypatch.setenv("AIW_DEPLOY_TIER", "dedicated")
    monkeypatch.setenv("AIW_DEDICATED_TENANT_ID", "acme_corp")
    monkeypatch.setenv("AIW_DEDICATED_TENANT_SLUG", "acme")
    monkeypatch.setenv(
        "AIW_DEDICATED_TENANT_DISPLAY_NAME", "Acme Corp"
    )
    from app.core.config import get_settings

    get_settings.cache_clear()  # type: ignore[attr-defined]

    resp = client.get("/v1/meta/tier-status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["deploy_tier"] == "dedicated"
    assert body["dedicated_tenant_id"] == "acme_corp"
    assert body["dedicated_tenant_slug"] == "acme"
    assert body["dedicated_tenant_display_name"] == "Acme Corp"

    get_settings.cache_clear()  # type: ignore[attr-defined]


def test_tier_status_reports_isolated_tenant_count(client) -> None:
    update_tenant_config(
        _admin("tenant_a"),
        TenantConfigUpdateRequest(isolation_tier="isolated_data"),
        tier_change_allowed=True,
    )
    store.tenant_databases["tenant_a"] = {
        "tenant_id": "tenant_a",
        "connection_url": "sqlite+pysqlite:///:memory:",
        "kms_key_id": None,
        "provisioned_at": datetime.now(timezone.utc),
        "updated_at": datetime.now(timezone.utc),
    }
    resp = client.get("/v1/meta/tier-status")
    body = resp.json()
    assert body["isolated_tenant_count"] == 1


# ---------------------------------------------------------------------------
# bootstrap_dedicated_tenant
# ---------------------------------------------------------------------------


def test_bootstrap_dedicated_tenant_seeds_org_and_config(client) -> None:
    bootstrap_dedicated_tenant(
        tenant_id="acme_corp",
        slug="acme",
        display_name="Acme Corp",
    )
    org_payload = store.organizations.get("acme_corp")
    assert org_payload is not None
    assert org_payload["slug"] == "acme"
    assert org_payload["name"] == "Acme Corp"

    cfg = get_tenant_config("acme_corp")
    assert cfg.isolation_tier == "dedicated"
    assert cfg.branding.display_name == "Acme Corp"
    assert cfg.config_version == 1
    assert cfg.updated_by_user_id is None


def test_bootstrap_dedicated_tenant_is_idempotent(client) -> None:
    bootstrap_dedicated_tenant(
        tenant_id="acme_corp",
        slug="acme",
        display_name="Acme Corp",
    )
    # Second call doesn't error or create duplicates.
    bootstrap_dedicated_tenant(
        tenant_id="acme_corp",
        slug="acme",
        display_name="Acme Corp",
    )
    matching = [
        o for o in store.organizations.values() if o["slug"] == "acme"
    ]
    assert len(matching) == 1


def test_bootstrap_rejects_empty_tenant_id(client) -> None:
    import pytest

    with pytest.raises(DedicatedTenantBootstrapError):
        bootstrap_dedicated_tenant(
            tenant_id="", slug="acme", display_name="Acme"
        )
