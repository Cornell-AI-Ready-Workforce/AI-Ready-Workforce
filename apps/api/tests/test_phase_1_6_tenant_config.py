"""Phase 1.6 — TenantConfigModel + endpoints + branding validation.

Covers:
* GET /v1/tenant/public-profile — readable by any authenticated user.
* GET /v1/admin/tenant/config — admin/hiring_manager only.
* PUT /v1/admin/tenant/config — admin only, audited, validated, bumps
  config_version, supports partial updates.
* Branding validation refuses SVG, non-image logos, malformed colors,
  cross-tenant storage paths, and HTML in terminology.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tests_tenancy_postgres.staff_identity import provisioned_access_token
from app.schemas.tenancy import TenantConfig
from app.repositories import tenant_config
from app.services.org_directory import ensure_organization


def _authd(headers: dict[str, str], **extra: str) -> dict[str, str]:
    return {**headers, **extra}


def test_get_tenant_config_missing_fails_without_repair(client):
    for _attempt in range(2):
        with pytest.raises(RuntimeError, match="tenant_config_missing:tenant_missing"):
            tenant_config.get_tenant_config("tenant_missing")


def test_tenant_config_cannot_fabricate_active_shared_defaults():
    with pytest.raises(ValidationError):
        TenantConfig(tenant_id="tenant_unprovisioned")


# ---------------------------------------------------------------------------
# GET /v1/tenant/public-profile
# ---------------------------------------------------------------------------


def test_public_profile_returns_default_for_new_tenant(client, candidate_headers):
    response = client.get("/v1/tenant/public-profile", headers=candidate_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["organization_id"] == "tenant_a"
    assert body["display_name"]  # never empty
    assert body["branding"] == {
        "display_name": None,
        "logo_url": None,
        "primary_color": None,
        "accent_color": None,
        "terminology_overrides": {},
    }


def test_public_profile_reflects_admin_branding_changes(client, admin_headers, candidate_headers):
    put = client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={
            "branding": {
                "display_name": "Example College",
                "logo_url": "s3://aiw-operational/tenant_a/branding/logo.png",
                "primary_color": "#0071e3",
                "accent_color": "hsl(212, 100%, 47%)",
            },
        },
    )
    assert put.status_code == 200, put.text

    profile = client.get("/v1/tenant/public-profile", headers=candidate_headers)
    body = profile.json()
    assert body["display_name"] == "Example College"
    assert body["branding"]["primary_color"] == "#0071e3"


# ---------------------------------------------------------------------------
# GET /v1/admin/tenant/config
# ---------------------------------------------------------------------------


def test_admin_config_admin_can_read(client, admin_headers):
    response = client.get("/v1/admin/tenant/config", headers=admin_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["organization_id"] == "tenant_a"
    assert body["status"] == "active"
    assert body["isolation_tier"] == "shared"
    assert body["data_residency"] == "us"
    assert body["config_version"] == 1


# ---------------------------------------------------------------------------
# PUT /v1/admin/tenant/config — partial update + audit + version bump
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("tier", ["isolated_data", "dedicated"])
def test_admin_put_rejects_tier_change_but_accepts_unchanged(client, admin_headers, tier):
    path = "/v1/admin/tenant/config"
    before = client.get(path, headers=admin_headers).json()
    response = client.put(path, headers=admin_headers, json={"isolation_tier": tier})
    assert response.status_code == 409
    assert response.json()["error_code"] == "isolation_tier_change_requires_migrate_tenant_to_isolated"
    assert client.get(path, headers=admin_headers).json() == before
    unchanged = client.put(path, headers=admin_headers, json={"isolation_tier": before["isolation_tier"]})
    assert unchanged.status_code == 200
    assert unchanged.json()["isolation_tier"] == before["isolation_tier"]


def test_admin_put_bumps_version_and_emits_audit(client, admin_headers):
    response = client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={"data_residency": "eu"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["data_residency"] == "eu"
    assert body["config_version"] == 2  # bumped from default 1
    assert body["updated_by_user_id"] == "admin_1"

    audit = client.get("/v1/audit-logs", headers=admin_headers)
    entries = audit.json()["items"]
    matches = [e for e in entries if e["resource_type"] == "tenant_config"]
    assert matches, "expected an audit entry on tenant_config update"
    assert matches[-1]["action"] == "update"
    assert matches[-1]["metadata"]["config_version"] == 2
    assert matches[-1]["metadata"]["diff"]["data_residency"] == {"old": "us", "new": "eu"}


def test_admin_put_partial_update_preserves_other_fields(client, admin_headers):
    # Set initial values
    client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={
            "branding": {"primary_color": "#111111"},
            "data_residency": "eu",
        },
    )
    # Update only ai_policy
    response = client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={"ai_policy": {"reasoning_effort": "high"}},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ai_policy"] == {"reasoning_effort": "high"}
    assert body["data_residency"] == "eu"  # preserved
    assert body["branding"]["primary_color"] == "#111111"  # preserved
    assert body["config_version"] == 3


# ---------------------------------------------------------------------------
# Branding validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "branding,reason",
    [
        ({"logo_url": "data:image/png;base64,abc"}, "must end with .png or .webp"),
        ({"logo_url": "https://example.com/logo.svg"}, "must be a PNG/WebP image"),
        ({"logo_url": "http://insecure.example.com/logo.png"}, "https or tenant-owned storage"),
        ({"logo_url": "s3://aiw-operational/tenant_b/logo.png"}, "must use this tenant's prefix"),
        ({"primary_color": "red"}, "primary_color must be"),
        ({"accent_color": "blue"}, "accent_color must be"),
        ({"terminology_overrides": {"candidate": "<script>alert(1)</script>"}}, None),  # html stripped
    ],
)
def test_branding_validation(branding, reason, client, admin_headers):
    response = client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={"branding": branding},
    )
    if reason is None:
        # HTML stripped, but should succeed.
        assert response.status_code == 200, response.text
        terms = response.json()["branding"]["terminology_overrides"]
        assert terms.get("candidate") == "alert(1)"
    else:
        assert response.status_code == 400, response.text
        assert reason in response.json()["detail"]


def test_branding_color_accepts_hex_and_hsl(client, admin_headers):
    response = client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={
            "branding": {
                "primary_color": "#FF5733",  # uppercase hex normalized
                "accent_color": "hsl(120, 60%, 50%)",
            },
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["branding"]["primary_color"] == "#ff5733"
    assert body["branding"]["accent_color"] == "hsl(120, 60%, 50%)"


def test_cross_tenant_config_isolation(client, admin_headers):
    """Tenant B cannot read or modify Tenant A's config."""
    client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={"data_residency": "eu"},
    )
    ensure_organization("tenant_b", slug="tenant-b", name="Tenant B")
    tenant_b_admin = {
        "Authorization": f"Bearer {provisioned_access_token(role='admin', user_id='admin_b', tenant_id='tenant_b').access_token}"
    }
    response = client.get("/v1/admin/tenant/config", headers=tenant_b_admin)
    assert response.status_code == 200
    body = response.json()
    assert body["organization_id"] == "tenant_b"
    assert body["data_residency"] == "us"  # tenant_b has its own default
