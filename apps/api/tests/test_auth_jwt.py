import pytest

from app.core.config import get_settings
from app.core.security import issue_access_token
from app.services.org_directory import ensure_organization, ensure_user, ensure_membership


def test_bootstrap_provisions_staff_and_audits_token(client):
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.identity import MembershipModel
    from app.repositories.store import store

    response = client.post(
        "/v1/auth/token", headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
        json={"role": "admin", "user_id": "unprovisioned", "tenant_id": "bootstrap_new"},
    )
    assert response.status_code == 201, response.text
    authorized = client.get("/v1/cases", headers={"Authorization": f"Bearer {response.json()['access_token']}"})
    assert authorized.status_code == 200, authorized.text
    with SessionLocal() as db:
        member = db.scalar(select(MembershipModel).where(MembershipModel.user_id == "unprovisioned"))
        assert member.is_active and member.organization_id == "bootstrap_new" and member.role == "admin"
        assert any(entry["action"] == "bootstrap_staff_token" and entry["resource_id"] == member.id
                   for entry in store.audit_logs)


@pytest.mark.parametrize("org_status", ["suspended", "archived"])
def test_bootstrap_refuses_inactive_organization_without_writes(client, org_status):
    from app.db.session import SessionLocal
    from app.models.identity import MembershipModel, UserModel
    from app.models.organizations import OrganizationModel

    ensure_organization("bootstrap_inactive")
    with SessionLocal.begin() as db:
        db.get(OrganizationModel, "bootstrap_inactive").status = org_status
    response = client.post(
        "/v1/auth/token", headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
        json={"role": "admin", "user_id": "inactive_user", "tenant_id": "bootstrap_inactive"},
    )
    assert response.status_code == 403, response.text
    assert response.json()["error_code"] == f"organization_{org_status}"
    assert "access_token" not in response.text
    with SessionLocal() as db:
        assert db.query(MembershipModel).filter_by(user_id="inactive_user").count() == 0
        assert db.get(UserModel, "inactive_user") is None


def test_staff_token_mint_rejects_missing_membership(client):
    import pytest
    from fastapi import HTTPException

    with pytest.raises(HTTPException, match="Provision an active staff membership") as error:
        issue_access_token(role="admin", user_id="unprovisioned", tenant_id="tenant_a")
    assert error.value.status_code == 409


def test_bootstrap_reuses_active_membership_without_changes(client, admin_headers):
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.identity import MembershipModel, UserModel

    with SessionLocal() as db:
        member = db.scalar(select(MembershipModel).where(MembershipModel.user_id == "admin_1"))
        member_id, version = member.id, member.auth_version
        email = db.get(UserModel, "admin_1").email
    for _ in range(2):
        response = client.post("/v1/auth/token", headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
                               json={"role": "admin", "user_id": "admin_1", "tenant_id": "tenant_a"})
        assert response.status_code == 201, response.text
        assert client.get("/v1/cases", headers={"Authorization": f"Bearer {response.json()['access_token']}"}).status_code == 200
    with SessionLocal() as db:
        members = db.scalars(select(MembershipModel).where(MembershipModel.user_id == "admin_1")).all()
        assert len(members) == 1 and members[0].id == member_id
        assert members[0].is_active and members[0].auth_version == version and members[0].role == "admin"
        assert db.get(UserModel, "admin_1").email == email
    assert client.get("/v1/cases", headers=admin_headers).status_code == 200


@pytest.mark.parametrize("requested_role,member_active,user_active", [
    ("org_admin", True, True),
    ("org_staff", False, True),
    ("org_staff", True, False),
    ("org_admin", False, True),
    ("admin", True, True),
])
def test_bootstrap_refuses_existing_account_changes(client, operator_headers, requested_role, member_active, user_active):
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.identity import MembershipModel, UserModel
    from test_ws23_organizations import create_org
    from test_ws23_staff_auth import PASSWORD, add_staff, bearer, complete

    org = create_org(client, operator_headers)
    link = add_staff(client, operator_headers, org, role="org_staff")
    bearer(complete(client, link))
    with SessionLocal.begin() as db:
        member = db.get(MembershipModel, link["membership_id"])
        member.is_active = member_active
        user = db.get(UserModel, member.user_id)
        user.is_active = user_active
        user_id, password_hash, version = user.id, member.password_hash, member.auth_version
    response = client.post("/v1/auth/token", headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
                           json={"role": requested_role, "user_id": user_id, "tenant_id": org["organization_id"]})
    assert response.status_code == 409, response.text
    assert "access_token" not in response.json()
    assert "bootstrap" in response.json()["detail"].lower()
    with SessionLocal() as db:
        members = db.scalars(select(MembershipModel).where(
            MembershipModel.user_id == user_id, MembershipModel.organization_id == org["organization_id"],
        )).all()
        assert len(members) == 1
        assert (members[0].role, members[0].is_active, members[0].password_hash, members[0].auth_version) == (
            "org_staff", member_active, password_hash, version,
        )
        assert db.get(UserModel, user_id).is_active == user_active
    sign_in = client.post("/v1/staff-auth/sign-in", headers={"x-aiw-org-slug": "acme"},
                          json={"email": "admin@acme.example", "password": PASSWORD})
    assert sign_in.status_code == (200 if member_active and user_active else 401)
    if sign_in.status_code == 200:
        assert sign_in.json()["session"]["role"] == "org_staff"


@pytest.mark.parametrize("role", ["admin", "candidate"])
def test_bootstrap_refuses_production_even_when_enabled(client, monkeypatch, role):
    settings = get_settings()
    monkeypatch.setattr(settings, "runtime_env", "production")
    monkeypatch.setattr(settings, "bootstrap_auth_enabled", True)
    response = client.post("/v1/auth/token", headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
                           json={"role": role, "user_id": "production-refusal", "tenant_id": "tenant_a"})
    assert response.status_code == 403, response.text
    assert "production" in response.json()["detail"].lower()
    assert "access_token" not in response.json()


def test_bootstrap_mint_failure_rolls_back_membership_and_audit(client, monkeypatch):
    import pytest
    from app.api.v1.endpoints import auth
    from app.db.session import SessionLocal
    from app.models.identity import UserModel
    from app.repositories.store import store

    def fail_mint(**kwargs):
        raise RuntimeError("signing unavailable")

    monkeypatch.setattr(auth, "issue_access_token", fail_mint)
    before = list(store.audit_logs)
    with pytest.raises(RuntimeError, match="signing unavailable"):
        client.post("/v1/auth/token", headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
                    json={"role": "admin", "user_id": "rollback", "tenant_id": "tenant_a"})
    with SessionLocal() as db:
        assert db.get(UserModel, "rollback") is None
    assert list(store.audit_logs) == before


def test_protected_endpoint_requires_bearer_token(client):
    response = client.get("/v1/cases")
    assert response.status_code == 401


def test_header_spoof_without_bearer_is_rejected(client):
    response = client.get(
        "/v1/cases",
        headers={"X-Role": "admin", "X-User-Id": "admin_1", "X-Tenant-Id": "tenant_a"},
    )
    assert response.status_code == 401


def test_bootstrap_token_endpoint_issues_valid_token(client, hiring_specialist_headers):
    response = client.post(
        "/v1/auth/token",
        headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
        json={
            "role": "hiring_specialist",
            "user_id": "hiring_specialist_1",
            "organization_id": "tenant_a",
            "expires_in_seconds": 3600,
        },
    )
    assert response.status_code == 201
    payload = response.json()
    assert payload["token_type"] == "bearer"
    assert payload["access_token"]

    authorized = client.get(
        "/v1/cases",
        headers={"Authorization": f"Bearer {payload['access_token']}"},
    )
    assert authorized.status_code == 200


def test_bootstrap_token_endpoint_can_be_disabled_for_production(client):
    settings = get_settings()
    prior_enabled = settings.bootstrap_auth_enabled
    try:
        settings.bootstrap_auth_enabled = False
        response = client.post(
            "/v1/auth/token",
            headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
            json={
                "role": "hiring_specialist",
                "user_id": "hiring_specialist_1",
                "organization_id": "tenant_a",
                "expires_in_seconds": 3600,
            },
        )
        assert response.status_code == 404
        assert response.json()["detail"] == "Not Found"
    finally:
        settings.bootstrap_auth_enabled = prior_enabled


def test_bootstrap_token_endpoint_rejects_invalid_bootstrap_secret(client):
    response = client.post(
        "/v1/auth/token",
        headers={"X-Bootstrap-Token": "wrong-bootstrap-token"},
        json={
            "role": "hiring_specialist",
            "user_id": "hiring_specialist_1",
            "organization_id": "tenant_a",
            "expires_in_seconds": 3600,
        },
    )
    assert response.status_code == 401


def test_bootstrap_token_endpoint_rejects_unknown_role(client):
    response = client.post(
        "/v1/auth/token",
        headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
        json={"role": "manager", "user_id": "manager_1", "organization_id": "tenant_a", "expires_in_seconds": 3600},
    )
    assert response.status_code == 400


def test_invalid_bearer_token_is_rejected(client):
    response = client.get("/v1/cases", headers={"Authorization": "Bearer not-a-valid-token"})
    assert response.status_code == 401


def test_expired_token_is_rejected(client, admin_headers):
    expired = issue_access_token(role="admin", user_id="admin_1", tenant_id="tenant_a", expires_in_seconds=-5)
    response = client.get("/v1/cases", headers={"Authorization": f"Bearer {expired.access_token}"})
    assert response.status_code == 401


def test_tenant_claim_mismatch_returns_not_found(client, admin_headers):
    token = issue_access_token(role="admin", user_id="admin_1", tenant_id="tenant_a").access_token
    ensure_organization("tenant_b")
    ensure_user("hiring_specialist_1", email="hiring_specialist_1@fixtures.test")
    ensure_membership(organization_id="tenant_b", user_id="hiring_specialist_1", role="hiring_specialist")
    other_tenant_token = issue_access_token(
        role="hiring_specialist", user_id="hiring_specialist_1", tenant_id="tenant_b"
    ).access_token

    created = client.post(
        "/v1/cases",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "title": "Tenant Case",
            "scenario": "Tenant isolation check",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": [],
        },
    )
    assert created.status_code == 201
    case_id = created.json()["id"]

    fetch = client.get(
        f"/v1/cases/{case_id}",
        headers={"Authorization": f"Bearer {other_tenant_token}"},
    )
    assert fetch.status_code == 404
