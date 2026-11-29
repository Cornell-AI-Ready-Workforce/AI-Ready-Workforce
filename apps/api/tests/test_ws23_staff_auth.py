from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.identity import MembershipModel, StaffSetupTokenModel, UserModel
from app.models.organizations import OrganizationModel
from test_ws23_organizations import create_org
from app.core import staff_identity as identity

PASSWORD = "a long password 🐈"


@pytest.mark.parametrize("account", ["active", "unknown", "disabled_member", "disabled_user", "no_password"])
def test_sign_in_always_verifies_one_argon2_hash(client, operator_headers, monkeypatch, account):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from app.services import staff_auth

    org = create_org(client, operator_headers)
    link = add_staff(client, operator_headers, org)
    bearer(complete(client, link))
    with SessionLocal.begin() as db:
        member = db.get(MembershipModel, link["membership_id"])
        if account == "disabled_member":
            member.is_active = False
        elif account == "disabled_user":
            db.get(UserModel, member.user_id).is_active = False
        elif account == "no_password":
            member.password_hash = member.password_set_at = None
    verify = Mock(wraps=staff_auth.Argon2id.verify_phc_encoded)
    monkeypatch.setattr(staff_auth, "Argon2id", SimpleNamespace(verify_phc_encoded=verify))
    response = client.post(
        "/v1/staff-auth/sign-in", headers={"x-aiw-org-slug": "acme"},
        json={"email": "missing@acme.example" if account == "unknown" else "admin@acme.example", "password": PASSWORD},
    )
    assert response.status_code == (200 if account == "active" else 401), response.text
    verify.assert_called_once()
    assert verify.call_args.args[0] == PASSWORD.encode("utf-8")
    assert verify.call_args.args[1].startswith("$argon2id$v=19$m=65536,t=3,p=1$")


def add_staff(client, operator_headers, org, email="admin@acme.example", role="org_admin"):
    response = client.post(
        f"/v1/operator/organizations/{org['organization_id']}/staff",
        headers=operator_headers,
        json={"email": email, "role": role},
    )
    assert response.status_code == 201, response.text
    return response.json()


def complete(client, link, slug="acme", password=PASSWORD):
    return client.post(
        "/v1/staff-auth/setup/complete",
        headers={"x-aiw-org-slug": slug},
        json={"token": link["setup_url"].rsplit("/", 1)[1], "password": password, "password_confirmation": password},
    )


def bearer(response, slug="acme"):
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}", "x-aiw-org-slug": slug}


@pytest.mark.parametrize(("base_url", "org_origin"), [
    ("https://app.ai-ready-workforce.ai.cornell.edu", "https://acme.ai-ready-workforce.ai.cornell.edu"),
    ("https://app.qa--sandbox.example.com:8443/", "https://acme.qa--sandbox.example.com:8443"),
    ("http://localhost:3024", "http://acme.localhost:3024"),
    ("http://127.0.0.1:3024", "http://acme.localhost:3024"),
    ("http://test:3024", "http://acme.test:3024"),
    ("http://testserver:3024", "http://acme.test:3024"),
])
def test_setup_link_uses_configured_org_origin(client, operator_headers, monkeypatch, base_url, org_origin):
    monkeypatch.setattr(get_settings(), "app_base_url", base_url)
    org = create_org(client, operator_headers)
    link = add_staff(client, operator_headers, org)
    assert link["setup_url"].rsplit("/", 1)[0] == f"{org_origin}/setup"


@pytest.mark.parametrize("base_url", [
    None,
    "https://example.com",
    "app.example.com",
    "ftp://app.example.com",
    "http://[invalid",
    "http://localhost:invalid",
    "https://user:password@app.example.com",
    "https://app.example.com/wrong-base",
])
def test_setup_link_rejects_invalid_base_url_without_creating_staff(client, operator_headers, monkeypatch, base_url):
    monkeypatch.setattr(get_settings(), "app_base_url", base_url)
    org = create_org(client, operator_headers)
    response = client.post(
        f"/v1/operator/organizations/{org['organization_id']}/staff",
        headers=operator_headers,
        json={"email": "admin@acme.example", "role": "org_admin"},
    )
    assert response.status_code == 503, response.text
    assert "AIW_APP_BASE_URL" in response.json()["detail"]
    with SessionLocal() as db:
        assert db.scalar(select(MembershipModel).where(MembershipModel.organization_id == org["organization_id"])) is None
        assert db.scalar(select(StaffSetupTokenModel).where(StaffSetupTokenModel.tenant_id == org["organization_id"])) is None


@pytest.mark.parametrize("operator", [False, True])
@pytest.mark.parametrize("inactive", [False, True])
def test_staff_add_conflicts_have_distinct_codes(client, operator_headers, operator, inactive):
    org = create_org(client, operator_headers)
    admin = bearer(complete(client, add_staff(client, operator_headers, org)))
    existing = add_staff(client, operator_headers, org, email="member@acme.example", role="org_staff")
    if inactive:
        with SessionLocal.begin() as db:
            member = db.get(MembershipModel, existing["membership_id"])
            db.get(UserModel, member.user_id).is_active = False
    path = f"/v1/operator/organizations/{org['organization_id']}/staff" if operator else "/v1/org-portal/staff"
    response = client.post(path, headers=operator_headers if operator else admin,
                           json={"email": "member@acme.example", "role": "org_staff"})
    assert response.status_code == 409, response.text
    assert response.json()["error_code"] == ("user_inactive" if inactive else "staff_exists")


def test_setup_inspection_consumption_password_and_host(client, operator_headers):
    org = create_org(client, operator_headers)
    link = add_staff(client, operator_headers, org)
    token = link["setup_url"].rsplit("/", 1)[1]
    assert (datetime.fromisoformat(link["expires_at"]) - datetime.now(timezone.utc)).days == 6
    for _ in range(2):
        inspected = client.post(
            "/v1/staff-auth/setup/inspect", headers={"x-aiw-org-slug": "acme"}, json={"token": token}
        )
        assert inspected.status_code == 200
        assert inspected.json()["email"] == "admin@acme.example"
    assert complete(client, link, "foreign").status_code == 404
    assert complete(client, link, password="short").status_code == 422
    auth = complete(client, link)
    headers = bearer(auth)
    assert complete(client, link).status_code == 410
    assert "access_token" not in auth.json()["session"]
    session = client.get("/v1/auth/session", headers=headers)
    assert session.status_code == 200, session.text
    assert session.json()["portal_features"] == ["dashboard", "team"]
    assert session.json()["permissions"] == ["dashboard:read", "team:read", "team:manage"]
    with SessionLocal() as db:
        member = db.scalar(select(MembershipModel).where(MembershipModel.id == link["membership_id"]))
        assert member.password_hash.startswith("$argon2id$v=19$m=65536,t=3,p=1$")
        assert member.auth_version == 1
    response = client.get("/v1/org-portal/staff", headers={**headers, "x-aiw-org-slug": "other"})
    assert response.status_code == 403


@pytest.mark.parametrize("status", ["suspended", "archived"])
def test_inactive_organization_refuses_sign_in_and_setup(client, operator_headers, status):
    org = create_org(client, operator_headers)
    headers = bearer(complete(client, add_staff(client, operator_headers, org)))
    other_headers = bearer(complete(client, add_staff(client, operator_headers, org, "staff@acme.example", "org_staff")))
    pending = add_staff(client, operator_headers, org, "new@acme.example")
    path = f"/v1/operator/organizations/{org['organization_id']}"
    assert client.patch(path, headers=operator_headers, json={"status": status}).status_code == 200
    for token_headers in (headers, other_headers):
        assert client.get("/v1/auth/session", headers=token_headers).status_code == 401
    sign_in = {"email": "admin@acme.example", "password": PASSWORD}
    refused = client.post("/v1/staff-auth/sign-in", headers={"x-aiw-org-slug": "acme"}, json=sign_in)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error_code"] == f"organization_{status}"
    setup = complete(client, pending)
    assert setup.status_code == 403 and setup.json()["error_code"] == f"organization_{status}"
    assert client.patch(path, headers=operator_headers, json={"status": "active"}).status_code == 200
    for token_headers in (headers, other_headers):
        assert client.get("/v1/auth/session", headers=token_headers).status_code == 401
    fresh = bearer(client.post("/v1/staff-auth/sign-in", headers={"x-aiw-org-slug": "acme"}, json=sign_in))
    assert client.get("/v1/auth/session", headers=fresh).status_code == 200
    bearer(complete(client, pending))


@pytest.mark.parametrize("status", ["suspended", "archived"])
def test_resolve_staff_claims_refuses_inactive_org_with_matching_auth_version(client, operator_headers, status):
    from app.core.staff_identity import resolve_staff_claims

    org = create_org(client, operator_headers)
    link = add_staff(client, operator_headers, org)
    with SessionLocal.begin() as db:
        member = db.get(MembershipModel, link["membership_id"])
        claims = {
            "sub": member.user_id,
            "organization_id": org["organization_id"],
            "org_slug": "acme",
            "membership_id": member.id,
            "auth_version": member.auth_version,
        }
    assert resolve_staff_claims(claims) is not None
    with SessionLocal.begin() as db:
        db.get(OrganizationModel, org["organization_id"]).status = status
    assert resolve_staff_claims(claims) is None


def test_organization_revocation_updates_all_members_once_and_only_in_target_org(client, operator_headers):
    org = create_org(client, operator_headers)
    other = create_org(client, operator_headers, "other", "acme.example")
    members = [add_staff(client, operator_headers, org, f"member{i}@acme.example") for i in range(2)]
    foreign = add_staff(client, operator_headers, other, "member0@acme.example")
    with SessionLocal.begin() as db:
        db.get(MembershipModel, members[1]["membership_id"]).is_active = False
        for index, member in enumerate([*members, foreign]):
            db.get(MembershipModel, member["membership_id"]).auth_version = index + 3
    path = f"/v1/operator/organizations/{org['organization_id']}"
    for status, versions in [
        ("suspended", [4, 5, 5]),
        ("suspended", [4, 5, 5]),
        ("archived", [5, 6, 5]),
        ("active", [6, 7, 5]),
        ("active", [6, 7, 5]),
        ("archived", [7, 8, 5]),
    ]:
        assert client.patch(path, headers=operator_headers, json={"status": status}).status_code == 200
        with SessionLocal() as db:
            assert [
                db.get(MembershipModel, member["membership_id"]).auth_version for member in [*members, foreign]
            ] == versions


def test_organization_revocation_rolls_back_with_failed_audit(client, operator_headers, monkeypatch):
    from app.services import org_portal

    org = create_org(client, operator_headers)
    link = add_staff(client, operator_headers, org)
    headers = bearer(complete(client, link))

    def fail(*args, **kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(org_portal, "append_operator_audit_in_session", fail)
    with pytest.raises(RuntimeError, match="audit unavailable"):
        client.patch(
            f"/v1/operator/organizations/{org['organization_id']}",
            headers=operator_headers,
            json={"status": "suspended"},
        )
    with SessionLocal() as db:
        assert db.get(OrganizationModel, org["organization_id"]).status == "active"
        assert db.get(MembershipModel, link["membership_id"]).auth_version == 1
    assert client.get("/v1/auth/session", headers=headers).status_code == 200


def test_reset_and_disable_revoke_next_request_and_keep_pending_reset_active(client, operator_headers):
    org = create_org(client, operator_headers)
    link = add_staff(client, operator_headers, org)
    headers = bearer(complete(client, link))
    other_admin = bearer(complete(client, add_staff(client, operator_headers, org, "other@acme.example")))
    path = f"/v1/org-portal/staff/{link['membership_id']}"
    reset = client.post(path + "/setup-link", headers=headers)
    assert reset.status_code == 200, reset.text
    assert client.get("/v1/org-portal/staff", headers=headers).json()["items"][0]["status"] == "active"
    renewed = bearer(complete(client, reset.json()))
    assert client.get("/v1/auth/session", headers=headers).status_code == 401
    assert client.post(path + "/disable", headers=other_admin).status_code == 200
    assert client.get("/v1/auth/session", headers=renewed).status_code == 401
    assert complete(client, reset.json()).status_code == 410


@pytest.mark.parametrize("has_other_admin", [False, True])
def test_org_admin_cannot_disable_self(client, operator_headers, has_other_admin):
    org = create_org(client, operator_headers)
    link = add_staff(client, operator_headers, org)
    headers = bearer(complete(client, link))
    if has_other_admin:
        add_staff(client, operator_headers, org, "other@acme.example")
    response = client.post(f"/v1/org-portal/staff/{link['membership_id']}/disable", headers=headers)
    assert response.status_code == 409, response.text
    assert response.json()["error_code"] == "cannot_disable_self"
    assert client.get("/v1/auth/session", headers=headers).status_code == 200


def test_operator_cannot_disable_last_active_org_admin(client, operator_headers):
    org = create_org(client, operator_headers)
    link = add_staff(client, operator_headers, org)
    inactive = add_staff(client, operator_headers, org, "inactive@acme.example")
    add_staff(client, operator_headers, org, "staff@acme.example", "org_staff")
    with SessionLocal.begin() as db:
        db.get(MembershipModel, inactive["membership_id"]).is_active = False
    response = client.post(
        f"/v1/operator/organizations/{org['organization_id']}/staff/{link['membership_id']}/disable",
        headers=operator_headers,
    )
    assert response.status_code == 409, response.text
    assert response.json()["error_code"] == "last_org_admin"
    assert complete(client, link).status_code == 200


@pytest.mark.parametrize("operator", [False, True])
def test_concurrent_disables_preserve_last_org_admin(client, operator_headers, monkeypatch, operator):
    from threading import Barrier
    from app.services import org_portal

    org = create_org(client, operator_headers)
    links = [add_staff(client, operator_headers, org, f"admin{i}@acme.example") for i in range(2)]
    staff = [bearer(complete(client, link)) for link in links]
    ready = Barrier(2, timeout=5)
    original = org_portal.disable_staff

    def disable_together(*args):
        # Both requests have passed authentication before either disable starts.
        ready.wait()
        return original(*args)

    monkeypatch.setattr(org_portal, "disable_staff", disable_together)

    def disable(index):
        base = f"/v1/operator/organizations/{org['organization_id']}" if operator else "/v1/org-portal"
        return client.post(
            f"{base}/staff/{links[index]['membership_id']}/disable",
            headers=operator_headers if operator else staff[1 - index],
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(disable, range(2)))
    assert sorted(response.status_code for response in responses) == [200, 409]
    denied = next(response for response in responses if response.status_code == 409)
    assert denied.json()["error_code"] == "last_org_admin"
    disabled_id = next(response.json()["membership_id"] for response in responses if response.status_code == 200)
    with SessionLocal() as db:
        active = db.scalars(select(MembershipModel.id).where(
            MembershipModel.organization_id == org["organization_id"],
            MembershipModel.role == "org_admin", MembershipModel.is_active.is_(True),
        )).all()
        assert set(active) == {link["membership_id"] for link in links} - {disabled_id}


def test_setup_race_has_one_winner_and_expiry_boundary(client, operator_headers):
    org = create_org(client, operator_headers)
    link = add_staff(client, operator_headers, org)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: complete(client, link).status_code, range(2)))
    assert sorted(results) == [200, 410]
    link = add_staff(client, operator_headers, org, "expired@acme.example", "org_staff")
    from app.models.identity import StaffSetupTokenModel

    with SessionLocal.begin() as db:
        token = db.scalar(
            select(StaffSetupTokenModel).where(StaffSetupTokenModel.membership_id == link["membership_id"])
        )
        token.expires_at = datetime.now(timezone.utc)
    assert complete(client, link).status_code == 410


def test_domain_credentials_rate_limit_and_per_membership_password(client, operator_headers):
    org = create_org(client, operator_headers)
    link = add_staff(client, operator_headers, org)
    bearer(complete(client, link))
    second = create_org(client, operator_headers, "second")
    other = add_staff(client, operator_headers, second)
    bearer(complete(client, other, "second", "a second password"), "second")
    for email, password, expected in [
        ("admin@sub.acme.example", PASSWORD, 422),
        ("admin@acme.example", PASSWORD, 200),
        ("admin@acme.example", "a second password", 401),
        ("missing@acme.example", PASSWORD, 401),
    ]:
        result = client.post(
            "/v1/staff-auth/sign-in", headers={"x-aiw-org-slug": "acme"}, json={"email": email, "password": password}
        )
        assert result.status_code == expected, result.text
        if expected == 422:
            assert result.json()["error_code"] == "email_domain_mismatch"
    for _ in range(5):
        client.post(
            "/v1/staff-auth/sign-in",
            headers={"x-aiw-org-slug": "acme"},
            json={"email": "admin@acme.example", "password": "bad"},
        )
    limited = client.post(
        "/v1/staff-auth/sign-in",
        headers={"x-aiw-org-slug": "acme"},
        json={"email": "admin@acme.example", "password": PASSWORD},
    )
    assert limited.status_code == 429
    assert limited.headers["retry-after"] == "900"


def test_auth_store_and_limiter_fail_closed(client, operator_headers, monkeypatch):
    org = create_org(client, operator_headers)
    headers = bearer(complete(client, add_staff(client, operator_headers, org)))
    from app.core import rate_limit

    def fail(*args, **kwargs):
        raise RuntimeError("unavailable")

    monkeypatch.setattr(rate_limit.get_rate_limit_store(), "hit", fail)
    response = client.post(
        "/v1/staff-auth/sign-in",
        headers={"x-aiw-org-slug": "acme"},
        json={"email": "admin@acme.example", "password": PASSWORD},
    )
    assert response.status_code == 503

    monkeypatch.setattr(identity, "SessionLocal", fail)
    assert client.get("/v1/auth/session", headers=headers).status_code == 503


@pytest.mark.parametrize("action", ["setup-link", "disable"])
def test_reset_or_disable_during_setup_hashing_cannot_resurrect_token(client, operator_headers, monkeypatch, action):
    from threading import Event
    from app.services import staff_auth

    org = create_org(client, operator_headers)
    link = add_staff(client, operator_headers, org, role="org_staff")
    entered, release = Event(), Event()
    original = staff_auth.hash_password

    def delayed_hash(password):
        result = original(password)
        entered.set()
        assert release.wait(5)
        return result

    monkeypatch.setattr(staff_auth, "hash_password", delayed_hash)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(complete, client, link)
        try:
            assert entered.wait(5)
            response = client.post(
                f"/v1/operator/organizations/{org['organization_id']}/staff/{link['membership_id']}/{action}",
                headers=operator_headers,
            )
            assert response.status_code == 200, response.text
        finally:
            release.set()
        assert pending.result().status_code == 410
    with SessionLocal() as db:
        member = db.get(MembershipModel, link["membership_id"])
        assert member.password_hash is None
        assert member.is_active == (action == "setup-link")


def test_current_role_replaces_jwt_role_and_is_resolved_once(client, operator_headers, monkeypatch):
    org = create_org(client, operator_headers)
    link = add_staff(client, operator_headers, org)
    headers = bearer(complete(client, link))
    with SessionLocal.begin() as db:
        db.get(MembershipModel, link["membership_id"]).role = "org_staff"
    calls = []
    original = identity.resolve_staff_claims

    def resolve(claims):
        calls.append(1)
        return original(claims)

    monkeypatch.setattr(identity, "resolve_staff_claims", resolve)
    response = client.get("/v1/auth/session", headers=headers)
    assert response.status_code == 200
    assert response.json()["role"] == "org_staff"
    assert response.json()["permissions"] == ["dashboard:read", "team:read"]
    assert len(calls) == 1
    assert (
        client.post(
            "/v1/org-portal/staff", headers=headers, json={"email": "new@acme.example", "role": "org_staff"}
        ).status_code
        == 403
    )


def test_password_hashing_survives_concurrent_requests():
    # OpenSSL's multi-lane Argon2id deadlocks under concurrent calls on Linux
    # (cryptography 50 / OpenSSL 4.0); hashes must stay single-lane.
    import threading
    from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
    from app.services.staff_auth import hash_password

    stored = hash_password(PASSWORD)
    done = []

    def work():
        hash_password(PASSWORD)
        Argon2id.verify_phc_encoded(PASSWORD.encode("utf-8"), stored)
        done.append(True)

    threads = [threading.Thread(target=work, daemon=True) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert len(done) == 8
