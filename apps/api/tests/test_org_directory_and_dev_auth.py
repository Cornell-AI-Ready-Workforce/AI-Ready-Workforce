import pytest
from sqlalchemy import event

from app.db.session import engine
from app.services.org_directory import ensure_organization, get_organization
from app.repositories.store import store


def test_public_org_host_lookup_exposes_only_existence(client):
    ensure_organization("org_acme", slug="acme", name="Acme")
    ensure_organization("org_cc", slug="cc", name="CC")
    organization_rows = []

    def record_organization_rows(_conn, cursor, statement, _parameters, _context, _executemany):
        if "from organizations" in statement.lower():
            organization_rows.append(cursor.rowcount)

    event.listen(engine, "after_cursor_execute", record_organization_rows)
    try:
        known = client.get("/v1/tenant/by-slug/acme")
        missing = client.get("/v1/tenant/by-slug/missing")
    finally:
        event.remove(engine, "after_cursor_execute", record_organization_rows)

    assert known.status_code == 204
    assert known.content == b""
    assert missing.status_code == 404
    assert "organization_id" not in missing.text
    # Each lookup must return only its match from PostgreSQL, not every org.
    assert organization_rows == [1, 0]


def _bootstrap_org(
    client,
    *,
    name: str,
    slug: str,
    admin_email: str,
    hiring_manager_email: str,
    hiring_specialist_email: str,
):
    response = client.post(
        "/v1/dev/bootstrap-org",
        headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
        json={
            "name": name,
            "slug": slug,
            "admin_email": admin_email,
            "hiring_manager_email": hiring_manager_email,
            "hiring_specialist_email": hiring_specialist_email,
        },
    )
    assert response.status_code == 201
    return response.json()


def _login_as(client, *, org_slug: str, user_id: str):
    response = client.post(
        "/v1/dev/login-as",
        headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
        json={"org_slug": org_slug, "user_id": user_id},
    )
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize("org_status", ["suspended", "archived"])
@pytest.mark.parametrize("after_status_read", [False, True])
def test_dev_login_as_refuses_inactive_organization(client, monkeypatch, org_status, after_status_read):
    from app.db.session import SessionLocal
    from app.models.organizations import OrganizationModel

    payload = _bootstrap_org(
        client, name="Inactive", slug="inactive", admin_email="admin@inactive.test",
        hiring_manager_email="manager@inactive.test", hiring_specialist_email="specialist@inactive.test",
    )
    def deactivate():
        with SessionLocal.begin() as db:
            db.get(OrganizationModel, payload["organization"]["organization_id"]).status = org_status

    if after_status_read:
        from app.services import org_portal

        original = org_portal.require_active_organization_id

        def deactivate_after_read(*args, **kwargs):
            original(*args, **kwargs)
            deactivate()

        monkeypatch.setattr(org_portal, "require_active_organization_id", deactivate_after_read)
    else:
        deactivate()
    admin = next(item for item in payload["members"] if item["role"] == "admin")
    response = client.post(
        "/v1/dev/login-as", headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
        json={"org_slug": "inactive", "user_id": admin["user_id"]},
    )
    assert response.status_code == 403, response.text
    assert response.json()["error_code"] == f"organization_{org_status}"
    assert "access_token" not in response.text


def test_dev_org_bootstrap_and_login_as_returns_staff_session_contract(client):
    payload = _bootstrap_org(
        client,
        name="Acme Analytics",
        slug="acme",
        admin_email="admin@acme.test",
        hiring_manager_email="manager@acme.test",
        hiring_specialist_email="specialist@acme.test",
    )

    assert payload["organization"]["slug"] == "acme"
    assert payload["organization"]["organization_id"]
    member_roles = {item["role"] for item in payload["members"]}
    assert member_roles == {"admin", "hiring_manager", "hiring_specialist"}

    admin_member = next(item for item in payload["members"] if item["role"] == "admin")
    login = _login_as(client, org_slug="acme", user_id=admin_member["user_id"])

    assert login["token_type"] == "bearer"
    assert login["access_token"]
    assert login["session"]["organization_id"] == payload["organization"]["organization_id"]
    assert login["session"]["org_slug"] == "acme"
    assert login["session"]["role"] == "admin"
    assert login["session"]["user_id"] == admin_member["user_id"]

    me = client.get(
        "/v1/auth/session",
        headers={
            "Authorization": f"Bearer {login['access_token']}",
            "X-AIW-Org-Slug": "acme",
        },
    )
    assert me.status_code == 200
    assert me.json()["organization_id"] == payload["organization"]["organization_id"]
    assert me.json()["org_slug"] == "acme"

    config = client.get(
        "/v1/admin/tenant/config",
        headers={
            "Authorization": f"Bearer {login['access_token']}",
            "X-AIW-Org-Slug": "acme",
        },
    )
    assert config.status_code == 200, config.text
    assert config.json()["organization_id"] == payload["organization"]["organization_id"]
    assert config.json()["config_version"] == 1
    assert config.json()["status"] == "active"
    assert config.json()["isolation_tier"] == "shared"
    assert config.json()["data_residency"] == "us"


def test_missing_organization_read_does_not_provision_tenant_state(client):
    for _attempt in range(2):
        with pytest.raises(
            RuntimeError,
            match="organization_missing:tenant_missing",
        ):
            get_organization("tenant_missing")

    assert store.organizations.get("tenant_missing") is None
    assert store.tenant_configs.get("tenant_missing") is None


def test_dev_organizations_list_returns_real_members_per_org(client):
    acme = _bootstrap_org(
        client,
        name="Acme Analytics",
        slug="acme",
        admin_email="admin@acme.test",
        hiring_manager_email="manager@acme.test",
        hiring_specialist_email="specialist@acme.test",
    )
    ensure_organization("tenant_a", slug="tenant-a", name="Tenant A")

    response = client.get(
        "/v1/dev/organizations",
        headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
    )

    assert response.status_code == 200
    payload = response.json()
    acme_summary = next(item for item in payload["items"] if item["organization"]["slug"] == "acme")
    assert acme_summary["organization"]["organization_id"] == acme["organization"]["organization_id"]
    assert {item["role"] for item in acme_summary["members"]} == {"admin", "hiring_manager", "hiring_specialist"}

    legacy_summary = next(item for item in payload["items"] if item["organization"]["slug"] == "tenant-a")
    assert legacy_summary["members"] == []


def test_dev_org_cleanup_endpoint_keeps_only_aiw_demo(client):
    _bootstrap_org(
        client,
        name="Platform QA",
        slug="platform-qa-cleanup-endpoint",
        admin_email="admin@platform-qa-cleanup-endpoint.test",
        hiring_manager_email="manager@platform-qa-cleanup-endpoint.test",
        hiring_specialist_email="specialist@platform-qa-cleanup-endpoint.test",
    )
    ensure_organization("tenant_a", slug="tenant-a", name="Tenant A")

    response = client.post(
        "/v1/dev/organizations/cleanup",
        headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
        json={"dry_run": False},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["dry_run"] is False
    assert payload["seeded_demo_org"] is True
    assert set(payload["removed_slugs"]) == {"platform-qa-cleanup-endpoint", "tenant-a"}
    assert set(payload["removed_tenant_ids"]) == {"org_platform-qa-cleanup-endpoint", "tenant_a"}
    assert payload["kept_slugs"] == ["aiw-demo"]

    listed = client.get(
        "/v1/dev/organizations",
        headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
    )
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert [item["organization"]["slug"] for item in items] == ["aiw-demo"]


def test_dev_org_cleanup_endpoint_defaults_to_dry_run(client):
    ensure_organization("tenant_a", slug="tenant-a", name="Tenant A")

    response = client.post(
        "/v1/dev/organizations/cleanup",
        headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
        json={},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["dry_run"] is True
    assert payload["seeded_demo_org"] is True
    assert payload["removed_slugs"] == ["tenant-a"]
    assert payload["removed_tenant_ids"] == ["tenant_a"]
    assert payload["kept_slugs"] == ["aiw-demo"]

    listed = client.get(
        "/v1/dev/organizations",
        headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
    )
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert [item["organization"]["slug"] for item in items] == ["tenant-a"]


def test_dev_org_cleanup_endpoint_returns_conflict_when_role_cannot_clean(client, monkeypatch):
    from app.api.v1.endpoints import dev as dev_endpoints
    from app.services.dev_org_cleanup import DevOrgCleanupError

    def _refuse(*, dry_run: bool):
        raise DevOrgCleanupError("Database role has no DELETE on event_logs")

    monkeypatch.setattr(dev_endpoints, "cleanup_dev_organizations", _refuse)

    response = client.post(
        "/v1/dev/organizations/cleanup",
        headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
        json={"dry_run": False},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Database role has no DELETE on event_logs"


def test_team_management_is_scoped_to_the_current_organization(client):
    acme = _bootstrap_org(
        client,
        name="Acme Analytics",
        slug="acme",
        admin_email="admin@acme.test",
        hiring_manager_email="manager@acme.test",
        hiring_specialist_email="specialist@acme.test",
    )
    beta = _bootstrap_org(
        client,
        name="Beta Ops",
        slug="beta",
        admin_email="admin@beta.test",
        hiring_manager_email="manager@beta.test",
        hiring_specialist_email="specialist@beta.test",
    )

    acme_admin = next(item for item in acme["members"] if item["role"] == "admin")
    beta_admin = next(item for item in beta["members"] if item["role"] == "admin")

    acme_login = _login_as(client, org_slug="acme", user_id=acme_admin["user_id"])
    beta_login = _login_as(client, org_slug="beta", user_id=beta_admin["user_id"])

    acme_headers = {
        "Authorization": f"Bearer {acme_login['access_token']}",
        "X-AIW-Org-Slug": "acme",
    }
    beta_headers = {
        "Authorization": f"Bearer {beta_login['access_token']}",
        "X-AIW-Org-Slug": "beta",
    }

    created_invite = client.post(
        "/v1/team/invites",
        headers=acme_headers,
        json={"email": "new.specialist@acme.test", "role": "hiring_specialist"},
    )
    assert created_invite.status_code == 201
    invite = created_invite.json()
    assert invite["organization_id"] == acme["organization"]["organization_id"]
    assert invite["status"] == "pending"
    assert invite["invite_token"]

    listed_members = client.get("/v1/team/members", headers=acme_headers)
    assert listed_members.status_code == 200
    assert {item["organization_id"] for item in listed_members.json()["items"]} == {acme["organization"]["organization_id"]}

    listed_invites = client.get("/v1/team/invites", headers=beta_headers)
    assert listed_invites.status_code == 200
    assert listed_invites.json()["items"] == []

    forbidden = client.get("/v1/team/members", headers={**beta_headers, "X-AIW-Org-Slug": "acme"})
    assert forbidden.status_code == 403


def test_invite_acceptance_and_membership_updates_work_end_to_end(client):
    acme = _bootstrap_org(
        client,
        name="Acme Analytics",
        slug="acme",
        admin_email="admin@acme.test",
        hiring_manager_email="manager@acme.test",
        hiring_specialist_email="specialist@acme.test",
    )
    admin_member = next(item for item in acme["members"] if item["role"] == "admin")
    login = _login_as(client, org_slug="acme", user_id=admin_member["user_id"])
    headers = {
        "Authorization": f"Bearer {login['access_token']}",
        "X-AIW-Org-Slug": "acme",
    }

    invite_response = client.post(
        "/v1/team/invites",
        headers=headers,
        json={"email": "teammate@acme.test", "role": "hiring_specialist"},
    )
    assert invite_response.status_code == 201
    invite = invite_response.json()

    accepted = client.post(
        "/v1/team/invites/accept",
        json={
            "invite_token": invite["invite_token"],
            "display_name": "Teammate One",
        },
    )
    assert accepted.status_code == 200
    assert accepted.json() == {
        "org_slug": "acme",
        "organization_name": "Acme Analytics",
        "display_name": "Teammate One",
    }

    members = client.get("/v1/team/members", headers=headers)
    assert members.status_code == 200
    created_member = next(
        item
        for item in members.json()["items"]
        if item["email"] == "teammate@acme.test"
    )
    assert created_member["role"] == "hiring_specialist"
    assert created_member["is_active"] is True

    updated = client.patch(
        f"/v1/team/members/{created_member['membership_id']}",
        headers=headers,
        json={"role": "admin", "is_active": False},
    )
    assert updated.status_code == 200
    assert updated.json()["role"] == "admin"
    assert updated.json()["is_active"] is False

    relogin = client.post(
        "/v1/dev/login-as",
        headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
        json={
            "org_slug": "acme",
            "user_id": created_member["user_id"],
        },
    )
    assert relogin.status_code == 403


def test_developer_memberships_can_login_and_have_read_only_team_access(client):
    acme = _bootstrap_org(
        client,
        name="Acme Analytics",
        slug="acme",
        admin_email="admin@acme.test",
        hiring_manager_email="manager@acme.test",
        hiring_specialist_email="specialist@acme.test",
    )
    admin_member = next(item for item in acme["members"] if item["role"] == "admin")
    login = _login_as(client, org_slug="acme", user_id=admin_member["user_id"])
    admin_headers = {
        "Authorization": f"Bearer {login['access_token']}",
        "X-AIW-Org-Slug": "acme",
    }

    invite_response = client.post(
        "/v1/team/invites",
        headers=admin_headers,
        json={"email": "casey.rivers@example.test", "role": "developer"},
    )
    assert invite_response.status_code == 201
    invite = invite_response.json()
    assert invite["role"] == "developer"

    accepted = client.post(
        "/v1/team/invites/accept",
        json={
            "invite_token": invite["invite_token"],
            "display_name": "Casey Rivers",
        },
    )
    assert accepted.status_code == 200
    members = client.get(
        "/v1/team/members",
        headers=admin_headers,
    )
    assert members.status_code == 200
    developer = next(
        item
        for item in members.json()["items"]
        if item["email"] == "casey.rivers@example.test"
    )
    developer_login = _login_as(
        client,
        org_slug="acme",
        user_id=developer["user_id"],
    )

    developer_headers = {
        "Authorization": f"Bearer {developer_login['access_token']}",
        "X-AIW-Org-Slug": "acme",
    }
    members = client.get("/v1/team/members", headers=developer_headers)
    assert members.status_code == 200
    assert any(
        item["user_id"] == developer["user_id"]
        and item["role"] == "developer"
        for item in members.json()["items"]
    )

    forbidden_invite = client.post(
        "/v1/team/invites",
        headers=developer_headers,
        json={"email": "other@acme.test", "role": "hiring_specialist"},
    )
    assert forbidden_invite.status_code == 403


def test_hiring_managers_can_login_and_have_read_only_team_access(client):
    acme = _bootstrap_org(
        client,
        name="Acme Analytics",
        slug="acme",
        admin_email="admin@acme.test",
        hiring_manager_email="manager@acme.test",
        hiring_specialist_email="specialist@acme.test",
    )
    hiring_manager = next(item for item in acme["members"] if item["role"] == "hiring_manager")
    login = _login_as(client, org_slug="acme", user_id=hiring_manager["user_id"])

    assert login["session"]["role"] == "hiring_manager"

    manager_headers = {
        "Authorization": f"Bearer {login['access_token']}",
        "X-AIW-Org-Slug": "acme",
    }
    members = client.get("/v1/team/members", headers=manager_headers)
    assert members.status_code == 200
    assert any(item["role"] == "hiring_specialist" for item in members.json()["items"])

    forbidden_invite = client.post(
        "/v1/team/invites",
        headers=manager_headers,
        json={"email": "other@acme.test", "role": "hiring_specialist"},
    )
    assert forbidden_invite.status_code == 403
