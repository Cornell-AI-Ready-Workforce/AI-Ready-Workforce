from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.organizations import OrganizationModel, TenantConfigModel, TenantPublicProfileModel


def create_org(client, operator_headers, slug="acme", domain="acme.example"):
    response = client.post(
        "/v1/operator/organizations",
        headers=operator_headers,
        json={"name": "Acme", "slug": slug, "allowed_email_domain": domain},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_create_public_projection_defaults_and_duplicate(client, operator_headers):
    org = create_org(client, operator_headers)
    with SessionLocal() as db:
        assert db.get(TenantConfigModel, org["organization_id"]).portal_features == ["dashboard", "team"]
        assert db.get(TenantPublicProfileModel, org["organization_id"]).display_name == "Acme"
    public = client.get("/v1/org-portal/public?slug=acme")
    assert public.status_code == 200
    assert public.json() == {
        "slug": "acme",
        "name": "Acme",
        "allowed_email_domain": "acme.example",
        "staff_auth_mode": "password",
    }
    assert (
        client.post(
            "/v1/operator/organizations",
            headers=operator_headers,
            json={"name": "Duplicate", "slug": "acme", "allowed_email_domain": "acme.example"},
        ).status_code
        == 409
    )
    detail = client.get(f"/v1/operator/organizations/{org['organization_id']}", headers=operator_headers)
    assert detail.status_code == 200
    assert detail.json()["allowed_email_domain"] == "acme.example"
    assert detail.json()["created_at"] == org["created_at"]
    assert detail.json()["staff_count"] == 0
    assert detail.json()["entered_count"] == 0
    assert detail.json()["portal_activity_error"] is None
    assert detail.json()["assigned_scenario_count"] == 0
    assert detail.json()["assigned_scenarios"] == []


def test_creation_validation_and_atomic_audit(client, operator_headers, monkeypatch):
    for field in ("organization_id", "tenant_id"):
        response = client.post(
            "/v1/operator/organizations", headers=operator_headers,
            json={"name": "Acme", "slug": "acme", "allowed_email_domain": "acme.example", field: "client-selected"},
        )
        assert response.status_code == 422
    for slug, domain in [("operator", "acme.example"), ("a" * 33, "acme.example"), ("ok", "https://acme.example")]:
        response = client.post(
            "/v1/operator/organizations",
            headers=operator_headers,
            json={"name": "Acme", "slug": slug, "allowed_email_domain": domain},
        )
        assert response.status_code == 422
    from app.services import org_portal

    def fail(*args, **kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(org_portal, "append_operator_audit_in_session", fail)
    with __import__("pytest").raises(RuntimeError, match="audit unavailable"):
        create_org(client, operator_headers)
    with SessionLocal() as db:
        assert db.scalar(select(OrganizationModel).where(OrganizationModel.slug == "acme")) is None


def operator_audits(target):
    from app.models.events import PlatformOperatorAuditLogModel

    with SessionLocal() as db:
        return [
            (row.action, row.outcome)
            for row in db.scalars(
                select(PlatformOperatorAuditLogModel)
                .where(
                    PlatformOperatorAuditLogModel.target_tenant_id == target,
                    PlatformOperatorAuditLogModel.action.like("organization_%"),
                )
                .order_by(PlatformOperatorAuditLogModel.created_at, PlatformOperatorAuditLogModel.id)
            )
        ]


def test_operator_update_keeps_slug_and_audits_each_change(client, operator_headers):
    org = create_org(client, operator_headers)
    path = f"/v1/operator/organizations/{org['organization_id']}"
    renamed = client.patch(path, headers=operator_headers, json={"name": " Acme Health "})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json() == {
        "organization_id": org["organization_id"], "slug": "acme", "name": "Acme Health",
        "allowed_email_domain": "acme.example", "staff_auth_mode": "password", "status": "active",
    }
    assert client.get("/v1/org-portal/public?slug=acme").json()["name"] == "Acme Health"
    with SessionLocal() as db:
        assert db.get(TenantPublicProfileModel, org["organization_id"]).display_name == "Acme Health"
    changed = client.patch(path, headers=operator_headers, json={"allowed_email_domain": "Acme.ORG", "status": "suspended"})
    assert changed.status_code == 200, changed.text
    detail = client.get(path, headers=operator_headers).json()
    assert (detail["slug"], detail["allowed_email_domain"], detail["organization_status"]) == ("acme", "acme.org", "suspended")
    # Repeating the current values changes nothing and records nothing.
    assert client.patch(path, headers=operator_headers, json={"name": "Acme Health", "status": "suspended"}).status_code == 200
    assert operator_audits(org["organization_id"]) == [
        ("organization_create", "success"),
        ("organization_rename", "success"),
        ("organization_email_domain_change", "success"),
        ("organization_suspend", "success"),
    ]


def test_operator_update_validation_auth_and_denied_audit(client, operator_headers, admin_headers):
    org = create_org(client, operator_headers)
    path = f"/v1/operator/organizations/{org['organization_id']}"
    assert client.patch(path, json={"name": "No"}).status_code == 401
    assert client.patch(path, headers=admin_headers, json={"name": "No"}).status_code == 403
    for body in ({}, {"name": None}, {"name": " "}, {"slug": "other"}, {"status": "deleted"},
                 {"allowed_email_domain": None}, {"allowed_email_domain": "https://acme.example"},
                 {"organization_id": "client-selected"}):
        assert client.patch(path, headers=operator_headers, json=body).status_code == 422, body
    assert client.patch("/v1/operator/organizations/missing", headers=operator_headers, json={"name": "No"}).status_code == 404
    assert operator_audits("missing") == [("organization_update", "denied")]
    with SessionLocal.begin() as db:
        db.get(OrganizationModel, org["organization_id"]).is_scenario_library = True
    assert client.patch(path, headers=operator_headers, json={"name": "Library"}).status_code == 404
    with SessionLocal() as db:
        assert db.get(OrganizationModel, org["organization_id"]).name == "Acme"


def test_archived_organization_leaves_the_default_operator_list(client, operator_headers):
    kept = create_org(client, operator_headers, slug="kept", domain="kept.example")
    archived = create_org(client, operator_headers, slug="gone", domain="gone.example")
    path = f"/v1/operator/organizations/{archived['organization_id']}"
    assert client.patch(path, headers=operator_headers, json={"status": "archived"}).status_code == 200
    listed = client.get("/v1/operator/organizations", headers=operator_headers).json()
    ids = {item["organization_id"] for item in listed["items"]}
    assert kept["organization_id"] in ids and archived["organization_id"] not in ids
    assert listed["total"] == len(listed["items"])
    everything = client.get("/v1/operator/organizations?include_archived=true", headers=operator_headers).json()
    statuses = {item["organization_id"]: item["organization_status"] for item in everything["items"]}
    assert statuses[archived["organization_id"]] == "archived"
    assert statuses[kept["organization_id"]] == "active"
    assert client.get(path, headers=operator_headers).json()["organization_status"] == "archived"
