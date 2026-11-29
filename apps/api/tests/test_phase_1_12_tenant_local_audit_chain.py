"""Phase 1.12 — audit chains are tenant-local.

Each tenant has its own GENESIS->...->head chain. An entry written for
tenant B never appears in tenant A's chain and never alters A's
``prev_hash`` linkage. Verification must succeed independently for every
tenant.
"""

from __future__ import annotations

from tests_tenancy_postgres.staff_identity import provisioned_access_token
from app.services.org_directory import ensure_organization


def _bearer(role: str, user_id: str, tenant: str) -> dict[str, str]:
    token = provisioned_access_token(role=role, user_id=user_id, tenant_id=tenant).access_token
    return {"Authorization": f"Bearer {token}"}


def _emit_audit(client, headers: dict[str, str]) -> None:
    """Trigger a tenant_slug_mismatch audit by issuing a request with a wrong slug.

    This is a known audit-emission path (Phase 1.0) so each call appends a row.
    """
    response = client.get(
        "/v1/cases",
        headers={**headers, "x-aiw-org-slug": "intentionally-wrong"},
    )
    assert response.status_code == 403
    # Reset the dedup cache between calls so each request emits its own row.
    from app.core import security as _security
    with _security._slug_mismatch_dedup_lock:
        _security._slug_mismatch_dedup.clear()


def _all_audit_entries(client, headers: dict[str, str]) -> list[dict]:
    response = client.get("/v1/audit-logs", headers=headers)
    assert response.status_code == 200
    return response.json()["items"]


def test_each_tenant_chain_starts_at_genesis(client):
    ensure_organization("tenant_b")
    a_admin = _bearer("admin", "admin_a", "tenant_a")
    b_admin = _bearer("admin", "admin_b", "tenant_b")

    _emit_audit(client, a_admin)
    _emit_audit(client, b_admin)

    a_entries = _all_audit_entries(client, a_admin)
    b_entries = _all_audit_entries(client, b_admin)

    assert len(a_entries) == 1
    assert len(b_entries) == 1
    # Both chains start at GENESIS — neither was chained off the other.
    assert a_entries[0]["prev_hash"] == "GENESIS"
    assert b_entries[0]["prev_hash"] == "GENESIS"


def test_subsequent_entries_chain_within_tenant(client):
    a_admin = _bearer("admin", "admin_a", "tenant_a")
    _emit_audit(client, a_admin)
    _emit_audit(client, a_admin)
    _emit_audit(client, a_admin)

    entries = _all_audit_entries(client, a_admin)
    assert len(entries) == 3

    # Each entry's prev_hash matches the prior entry's entry_hash.
    sorted_entries = sorted(entries, key=lambda e: e["created_at"])
    assert sorted_entries[0]["prev_hash"] == "GENESIS"
    for prev, curr in zip(sorted_entries, sorted_entries[1:]):
        assert curr["prev_hash"] == prev["entry_hash"]


def test_cross_tenant_writes_do_not_break_chain(client):
    """Interleaved writes to different tenants must not link across chains."""
    ensure_organization("tenant_b")
    a_admin = _bearer("admin", "admin_a", "tenant_a")
    b_admin = _bearer("admin", "admin_b", "tenant_b")

    _emit_audit(client, a_admin)  # A: G -> a1
    _emit_audit(client, b_admin)  # B: G -> b1
    _emit_audit(client, a_admin)  # A: a1 -> a2
    _emit_audit(client, b_admin)  # B: b1 -> b2
    _emit_audit(client, a_admin)  # A: a2 -> a3

    a_entries = sorted(_all_audit_entries(client, a_admin), key=lambda e: e["created_at"])
    b_entries = sorted(_all_audit_entries(client, b_admin), key=lambda e: e["created_at"])

    assert len(a_entries) == 3
    assert len(b_entries) == 2

    assert a_entries[0]["prev_hash"] == "GENESIS"
    assert a_entries[1]["prev_hash"] == a_entries[0]["entry_hash"]
    assert a_entries[2]["prev_hash"] == a_entries[1]["entry_hash"]

    assert b_entries[0]["prev_hash"] == "GENESIS"
    assert b_entries[1]["prev_hash"] == b_entries[0]["entry_hash"]


def test_verify_endpoint_passes_for_each_tenant_independently(client):
    ensure_organization("tenant_b")
    a_admin = _bearer("admin", "admin_a", "tenant_a")
    b_admin = _bearer("admin", "admin_b", "tenant_b")
    _emit_audit(client, a_admin)
    _emit_audit(client, b_admin)
    _emit_audit(client, a_admin)

    a_verify = client.get("/v1/audit-logs/verify", headers=a_admin)
    b_verify = client.get("/v1/audit-logs/verify", headers=b_admin)
    assert a_verify.status_code == 200
    assert b_verify.status_code == 200
    assert a_verify.json()["valid"] is True
    assert b_verify.json()["valid"] is True
