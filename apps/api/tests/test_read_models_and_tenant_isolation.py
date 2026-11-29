from helpers import valid_publish_payload
import logging

import pytest

from tests_tenancy_postgres.staff_identity import provisioned_access_token
from app.schemas.task_families import TaskFamily
from app.schemas.cases import Rubric, TaskVariant
from app.services.org_directory import ensure_organization
from app.repositories.runtime import case_repository
from tests.resource_bootstrap import bootstrap_resources
from bound_family import publish_bound


@pytest.fixture(autouse=True)
def _reset_slug_mismatch_dedup():
    """The slug-mismatch audit dedup cache is process-global module state; clear
    it before each test so the mismatch-audit assertions are order-independent
    under randomized collection."""
    from app.core import security as security_module

    with security_module._slug_mismatch_dedup_lock:
        security_module._slug_mismatch_dedup.clear()
    yield


def test_get_and_list_endpoints_for_frontend_bootstrap(client, admin_headers, reviewer_headers):
    ids = bootstrap_resources(client, admin_headers, reviewer_headers)

    packs = client.get("/v1/business-context/packs", headers=reviewer_headers)
    assert packs.status_code == 200
    assert any(item["id"] == ids["pack_id"] for item in packs.json()["items"])

    pack = client.get(f"/v1/business-context/packs/{ids['pack_id']}", headers=reviewer_headers)
    assert pack.status_code == 200
    assert pack.json()["name"] == "Assessment Pack"

    cases = client.get("/v1/cases", headers=reviewer_headers)
    assert cases.status_code == 200
    assert any(item["id"] == ids["case_id"] for item in cases.json()["items"])

    case = client.get(f"/v1/cases/{ids['case_id']}", headers=reviewer_headers)
    assert case.status_code == 200
    assert case.json()["title"] == "Weekly Funnel Drop"

    families = client.get("/v1/task-families", headers=reviewer_headers)
    assert families.status_code == 200
    assert any(item["id"] == ids["task_family_id"] for item in families.json()["items"])

    family = client.get(f"/v1/task-families/{ids['task_family_id']}", headers=reviewer_headers)
    assert family.status_code == 200
    assert family.json()["status"] == "published"

    sessions = client.get("/v1/sessions", headers=reviewer_headers)
    assert sessions.status_code == 200
    assert any(item["id"] == ids["session_id"] for item in sessions.json()["items"])

    session = client.get(f"/v1/sessions/{ids['session_id']}", headers=reviewer_headers)
    assert session.status_code == 200
    assert session.json()["candidate_id"] == "candidate_1"


def test_sessions_list_accepts_bounded_limit(client, admin_headers, reviewer_headers):
    ids = bootstrap_resources(client, admin_headers, reviewer_headers)
    second = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={
            "task_family_id": ids["task_family_id"],
            "candidate_id": "candidate_2",
            "policy": {"raw_content_opt_in": False, "retention_ttl_days": 30},
        },
    )
    assert second.status_code == 201

    unbounded = client.get("/v1/sessions", headers=reviewer_headers)
    assert unbounded.status_code == 200
    assert len(unbounded.json()["items"]) == 2

    bounded = client.get("/v1/sessions?limit=1", headers=reviewer_headers)
    assert bounded.status_code == 200
    assert len(bounded.json()["items"]) == 1


def test_task_families_list_accepts_bounded_limit(client, admin_headers, reviewer_headers):
    ids = bootstrap_resources(client, admin_headers, reviewer_headers)

    rubric = case_repository.save_rubric(Rubric(dimensions=[], failure_modes=[]), owner_tenant_id="tenant_a")
    second_task_family = case_repository.save_task_family(
        TaskFamily(
            case_id=ids["case_id"],
            variants=[TaskVariant(prompt="Second variant")],
            rubric_id=rubric.id,
        )
    )

    unbounded = client.get("/v1/task-families", headers=reviewer_headers)
    assert unbounded.status_code == 200
    unbounded_ids = {item["id"] for item in unbounded.json()["items"]}
    assert ids["task_family_id"] in unbounded_ids
    assert str(second_task_family.id) in unbounded_ids

    bounded = client.get("/v1/task-families?limit=1", headers=reviewer_headers)
    assert bounded.status_code == 200
    assert len(bounded.json()["items"]) == 1


def test_cross_tenant_reads_and_mutations_are_blocked(client, admin_headers, reviewer_headers):
    ids = bootstrap_resources(client, admin_headers, reviewer_headers)
    ensure_organization("tenant_b", slug="tenant-b", name="Tenant B")
    tenant_b_admin = {
        "Authorization": f"Bearer {provisioned_access_token(role='admin', user_id='admin_b', tenant_id='tenant_b').access_token}"
    }
    tenant_b_reviewer = {
        "Authorization": f"Bearer {provisioned_access_token(role='hiring_specialist', user_id='hiring_specialist_b', tenant_id='tenant_b').access_token}"
    }

    case_patch = client.patch(
        f"/v1/cases/{ids['case_id']}",
        headers=tenant_b_admin,
        json={"title": "Hacked title"},
    )
    assert case_patch.status_code == 404

    case_get = client.get(f"/v1/cases/{ids['case_id']}", headers=tenant_b_reviewer)
    assert case_get.status_code == 404

    family_publish = publish_bound(client, ids['task_family_id'], headers=tenant_b_reviewer, json=valid_publish_payload())
    assert family_publish.status_code == 404

    session_get = client.get(f"/v1/sessions/{ids['session_id']}", headers=tenant_b_reviewer)
    assert session_get.status_code == 404


def test_candidate_can_only_get_own_session(client, admin_headers, reviewer_headers, candidate_headers):
    ids = bootstrap_resources(client, admin_headers, reviewer_headers)
    own = client.get(f"/v1/sessions/{ids['session_id']}", headers=candidate_headers)
    assert own.status_code == 200

    other_candidate_headers = {
        "Authorization": f"Bearer {provisioned_access_token(role='candidate', user_id='candidate_other', tenant_id='tenant_a').access_token}"
    }
    other = client.get(f"/v1/sessions/{ids['session_id']}", headers=other_candidate_headers)
    assert other.status_code == 404


def test_slug_header_mismatch_blocks_request_and_emits_audit(client, admin_headers):
    """Tenant source-of-truth: slug header may not override the JWT-verified tenant.

    A request carrying a tenant_a access token and an x-aiw-org-slug for a
    different tenant must be rejected with 403, and the rejection must be
    recorded on tenant_a's audit chain (the JWT-verified tenant).
    """
    response = client.get(
        "/v1/cases",
        headers={**admin_headers, "x-aiw-org-slug": "tenant-b"},
    )
    assert response.status_code == 403

    audit_response = client.get("/v1/audit-logs", headers=admin_headers)
    assert audit_response.status_code == 200
    entries = audit_response.json()["items"]
    mismatches = [e for e in entries if e["action"] == "tenant_slug_mismatch"]
    assert mismatches, "expected a tenant_slug_mismatch audit entry on tenant_a's chain"
    entry = mismatches[0]
    assert entry["organization_id"] == "tenant_a"
    assert entry["actor_role"] == "admin"
    metadata = entry["metadata"]
    assert metadata["verified_tenant_id"] == "tenant_a"
    assert metadata["verified_org_slug"] == "tenant-a"
    assert metadata["requested_slug"] == "tenant-b"
    assert metadata["request_path"] == "/v1/cases"
    assert metadata["actor_id"] == "admin_1"
    assert metadata["source_type"] == "staff_session"


def test_matching_slug_header_does_not_emit_audit(client, admin_headers):
    """The audit event fires only on mismatch — matching slug headers are silent."""
    response = client.get(
        "/v1/cases",
        headers={**admin_headers, "x-aiw-org-slug": "tenant-a"},
    )
    assert response.status_code == 200

    audit_response = client.get("/v1/audit-logs", headers=admin_headers)
    assert audit_response.status_code == 200
    entries = audit_response.json()["items"]
    assert not [e for e in entries if e["action"] == "tenant_slug_mismatch"]


def test_slug_mismatch_audit_is_deduplicated_within_window(client, admin_headers):
    """Repeated mismatches from the same actor within the dedup window emit one audit entry."""
    for _ in range(5):
        response = client.get(
            "/v1/cases",
            headers={**admin_headers, "x-aiw-org-slug": "tenant-b"},
        )
        assert response.status_code == 403

    audit_response = client.get("/v1/audit-logs", headers=admin_headers)
    entries = audit_response.json()["items"]
    mismatches = [e for e in entries if e["action"] == "tenant_slug_mismatch"]
    assert len(mismatches) == 1, (
        f"expected dedup to collapse 5 mismatches to 1 audit entry, got {len(mismatches)}"
    )


def test_slug_mismatch_audit_failure_emits_sanitized_fallback(
    client,
    admin_headers,
    monkeypatch,
    caplog,
):
    private_marker = "alice@example.com SSN 123-45-6789"

    def failed_audit(*args, **kwargs):
        raise RuntimeError(private_marker)

    monkeypatch.setattr("app.repositories.audit.audit", failed_audit)

    with caplog.at_level(logging.ERROR, logger="aiw.security"):
        response = client.get(
            "/v1/cases",
            headers={
                **admin_headers,
                "x-aiw-org-slug": "tenant-b",
                "x-request-id": "slug-audit-fallback-1",
            },
        )

    assert response.status_code == 403
    record = next(
        record
        for record in caplog.records
        if record.getMessage() == "tenant_slug_mismatch_audit_failed"
    )
    assert record.request_id == "slug-audit-fallback-1"
    assert record.verified_tenant_id == "tenant_a"
    assert record.requested_slug == "tenant-b"
    assert record.error_type == "RuntimeError"
    assert private_marker not in caplog.text
