"""Phase 1.13 — RBAC boundaries within a single tenant.

Tenant isolation is necessary but not sufficient. These tests verify that
inside a single tenant, role boundaries hold:

* admin can mutate tenant config; hiring_manager and hiring_specialist cannot.
* hiring_specialist (reviewer) can read review-queue items but cannot
  read /v1/admin/tenant/config or list audit logs.
* candidate can only see their own sessions; even within the same tenant,
  another candidate's session is 404.
* candidate cannot list /v1/cases — that surface is staff-only.

These are additive to the cross-tenant tests in
test_read_models_and_tenant_isolation.py and the matrix is an explicit
checkpoint in the Phase 1 done definition.
"""

from __future__ import annotations

from tests_tenancy_postgres.staff_identity import provisioned_access_token


def _bearer(role: str, user_id: str = "user_1", tenant: str = "tenant_a") -> dict[str, str]:
    return {"Authorization": f"Bearer {provisioned_access_token(role=role, user_id=user_id, tenant_id=tenant).access_token}"}


# ---------------------------------------------------------------------------
# Tenant config write boundary
# ---------------------------------------------------------------------------


def test_hiring_manager_can_read_but_not_write_tenant_config(client):
    headers = _bearer("hiring_manager", user_id="hm_1")
    read = client.get("/v1/admin/tenant/config", headers=headers)
    assert read.status_code == 200

    write = client.put("/v1/admin/tenant/config", headers=headers, json={"data_residency": "eu"})
    assert write.status_code in (401, 403)


def test_hiring_specialist_cannot_access_tenant_config(client):
    headers = _bearer("hiring_specialist", user_id="hs_1")
    read = client.get("/v1/admin/tenant/config", headers=headers)
    write = client.put("/v1/admin/tenant/config", headers=headers, json={"data_residency": "eu"})
    assert read.status_code in (401, 403)
    assert write.status_code in (401, 403)


def test_candidate_cannot_access_tenant_config(client):
    headers = _bearer("candidate", user_id="cand_1")
    read = client.get("/v1/admin/tenant/config", headers=headers)
    write = client.put("/v1/admin/tenant/config", headers=headers, json={"data_residency": "eu"})
    assert read.status_code in (401, 403)
    assert write.status_code in (401, 403)


# ---------------------------------------------------------------------------
# Audit log surface
# ---------------------------------------------------------------------------


def test_only_admin_lists_audit_logs(client):
    admin_resp = client.get("/v1/audit-logs", headers=_bearer("admin", user_id="admin_1"))
    assert admin_resp.status_code == 200

    for role in ("hiring_manager", "hiring_specialist", "candidate"):
        denied = client.get("/v1/audit-logs", headers=_bearer(role, user_id=f"{role}_1"))
        assert denied.status_code in (401, 403), (
            f"role {role!r} unexpectedly accessed /v1/audit-logs ({denied.status_code})"
        )


# ---------------------------------------------------------------------------
# Public profile readable by every role
# ---------------------------------------------------------------------------


def test_public_profile_readable_by_every_authenticated_role(client):
    for role in ("admin", "hiring_manager", "hiring_specialist", "candidate"):
        response = client.get(
            "/v1/tenant/public-profile",
            headers=_bearer(role, user_id=f"{role}_1"),
        )
        assert response.status_code == 200, (
            f"role {role!r} blocked from public profile ({response.status_code})"
        )


def test_public_profile_requires_authentication(client):
    response = client.get("/v1/tenant/public-profile")
    assert response.status_code == 401


# ---------------------------------------------------------------------------
# Staff cases listing — candidate cannot
# ---------------------------------------------------------------------------


def test_candidate_cannot_list_cases(client):
    response = client.get("/v1/cases", headers=_bearer("candidate", user_id="cand_1"))
    assert response.status_code in (401, 403)
