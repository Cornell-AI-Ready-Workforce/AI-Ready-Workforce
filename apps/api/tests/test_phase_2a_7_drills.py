"""Phase 2A.7 — operational drill services: smoke + behavior tests.

Exercises ``audit_drill.verify_tenant_chain`` and
``tenant_export.export_tenant`` against the SQLite test DB so we get
TDD-style coverage of their core logic. The CLI scripts in
apps/api/scripts/ are thin shims that delegate to these services.
"""

from __future__ import annotations

import pytest

from tests_tenancy_postgres.staff_identity import provisioned_access_token
from app.services.audit_drill import verify_tenant_chain
from app.services.org_directory import ensure_organization
from app.services.tenant_export import export_tenant


def test_verify_tenant_audit_chain_passes_for_clean_chain(client, admin_headers):
    """A tenant with a few real audit entries verifies cleanly."""
    from app.core import security as _security

    with _security._slug_mismatch_dedup_lock:
        _security._slug_mismatch_dedup.clear()
    for _ in range(3):
        client.get("/v1/cases", headers={**admin_headers, "x-aiw-org-slug": "wrong"})
        with _security._slug_mismatch_dedup_lock:
            _security._slug_mismatch_dedup.clear()

    ok, findings = verify_tenant_chain("tenant_a")
    assert ok, f"expected clean chain, got: {findings}"


def test_verify_tenant_audit_chain_returns_ok_for_empty_tenant(client):
    ensure_organization("tenant_with_no_audit_entries")
    ok, findings = verify_tenant_chain("tenant_with_no_audit_entries")
    assert ok
    assert findings == []


def test_export_tenant_data_returns_json_summary(client, admin_headers):
    """The export drill returns per-table count summaries."""
    from tests.resource_bootstrap import bootstrap_resources

    reviewer_token = provisioned_access_token(
        role="hiring_specialist", user_id="hiring_specialist_1", tenant_id="tenant_a"
    ).access_token
    reviewer_headers = {"Authorization": f"Bearer {reviewer_token}"}
    bootstrap_resources(client, admin_headers, reviewer_headers)

    report = export_tenant("tenant_a", limit=5)
    assert report["tenant_id"] == "tenant_a"
    assert "tables" in report
    sessions_summary = report["tables"].get("sessions")
    assert sessions_summary is not None
    assert sessions_summary["count"] >= 1


def test_export_tenant_data_rejects_empty_tenant_id(client):
    with pytest.raises(ValueError):
        export_tenant("")
