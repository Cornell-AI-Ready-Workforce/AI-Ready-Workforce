from app.db.session import SessionLocal
from app.models.organizations import TenantConfigModel
from test_ws23_organizations import create_org
from test_ws23_staff_auth import add_staff, bearer, complete


def test_legacy_draft_config_remains_readable_and_recoverable(client, admin_headers):
    path = "/v1/admin/tenant/config"
    assert client.put(path, headers=admin_headers, json={"status": "draft"}).status_code == 200
    session = client.get("/v1/auth/session", headers=admin_headers)
    assert session.status_code == 200, session.text
    config = client.get(path, headers=admin_headers)
    assert config.status_code == 200, config.text
    assert config.json()["status"] == "draft"
    restored = client.put(path, headers=admin_headers, json={"status": "active"})
    assert restored.status_code == 200, restored.text
    assert restored.json()["status"] == "active"


def test_ws23_auth_setup_and_portal_still_require_active_config(client, operator_headers):
    from test_ws23_staff_auth import PASSWORD

    org = create_org(client, operator_headers)
    link = add_staff(client, operator_headers, org)
    staff = bearer(complete(client, link))
    reset = client.post(f"/v1/org-portal/staff/{link['membership_id']}/setup-link", headers=staff).json()
    with SessionLocal.begin() as db:
        db.get(TenantConfigModel, org["organization_id"]).status = "draft"
    sign_in = client.post(
        "/v1/staff-auth/sign-in", headers={"x-aiw-org-slug": "acme"},
        json={"email": "admin@acme.example", "password": PASSWORD},
    )
    inspect = client.post(
        "/v1/staff-auth/setup/inspect", headers={"x-aiw-org-slug": "acme"},
        json={"token": reset["setup_url"].rsplit("/", 1)[1]},
    )
    assert sign_in.status_code == 503
    assert inspect.status_code == 503
    assert complete(client, reset).status_code == 503
    assert client.get("/v1/org-portal/staff", headers=staff).status_code == 503


def test_hidden_api_features_precede_permissions_and_are_live(client, operator_headers):
    org = create_org(client, operator_headers)
    staff = bearer(complete(client, add_staff(client, operator_headers, org, role="org_staff")))
    assert (
        client.post(
            "/v1/org-portal/staff", headers=staff, json={"email": "new@acme.example", "role": "org_staff"}
        ).status_code
        == 403
    )
    for path in (
        "/v1/cases",
        "/v1/employer/cases",
        "/v1/employer/review-queue",
        "/v1/jobs",
        "/v1/assessment-runs",
        "/v1/generator-conversations",
        "/v1/admin/tenant/config",
    ):
        response = client.get(path, headers=staff)
        assert response.status_code == 404, (path, response.text)
    with SessionLocal.begin() as db:
        db.get(TenantConfigModel, org["organization_id"]).portal_features = ["dashboard"]
    assert client.get("/v1/org-portal/staff", headers=staff).status_code == 404
    assert (
        client.post(
            "/v1/org-portal/staff", headers=staff, json={"email": "new@acme.example", "role": "org_staff"}
        ).status_code
        == 404
    )


def test_unknown_feature_rejected_by_database(client):
    import pytest
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError), SessionLocal.begin() as db:
        db.get(TenantConfigModel, "tenant_a").portal_features = ["unknown"]
