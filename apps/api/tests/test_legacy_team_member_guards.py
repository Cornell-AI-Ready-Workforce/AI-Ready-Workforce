"""The legacy PATCH /v1/team/members path keeps the staff-portal disable safeguards."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import monotonic, sleep

import pytest
from sqlalchemy import select, text

from app.core.security import issue_access_token
from app.db.session import SessionLocal
from app.models.identity import MembershipModel, StaffSetupTokenModel
from app.services.org_directory import ensure_membership, ensure_user
from test_ws23_organizations import create_org
from test_ws23_staff_auth import add_staff, bearer, complete


def legacy_admin(org, user_id="legacy_admin"):
    # Only the legacy `admin` role reaches PATCH /v1/team/members.
    ensure_user(user_id, email=f"{user_id}@acme.example")
    ensure_membership(organization_id=org["organization_id"], user_id=user_id, role="admin")
    token = issue_access_token(role="admin", user_id=user_id, tenant_id=org["organization_id"])
    return {"Authorization": f"Bearer {token.access_token}", "x-aiw-org-slug": "acme"}


def membership_id(org, user_id):
    with SessionLocal() as db:
        return db.scalar(select(MembershipModel.id).where(
            MembershipModel.organization_id == org["organization_id"], MembershipModel.user_id == user_id))


def patch(client, headers, membership_id, body):
    return client.patch(f"/v1/team/members/{membership_id}", headers=headers, json=body)


@pytest.mark.parametrize("body", [{"is_active": False}, {"role": "hiring_manager"}])
def test_legacy_update_keeps_last_active_org_admin(client, operator_headers, body):
    org = create_org(client, operator_headers)
    link = add_staff(client, operator_headers, org)
    admin = bearer(complete(client, link))
    response = patch(client, legacy_admin(org), link["membership_id"], body)
    assert response.status_code == 409, response.text
    assert response.json()["error_code"] == "last_org_admin"
    assert client.get("/v1/auth/session", headers=admin).status_code == 200
    with SessionLocal() as db:
        member = db.get(MembershipModel, link["membership_id"])
        assert (member.role, member.is_active, member.auth_version) == ("org_admin", True, 1)


def test_legacy_update_refuses_self_disable(client, operator_headers):
    org = create_org(client, operator_headers)
    headers = legacy_admin(org)
    legacy_admin(org, "other_admin")
    response = patch(client, headers, membership_id(org, "legacy_admin"), {"is_active": False})
    assert response.status_code == 409, response.text
    assert (response.json()["error_code"], response.json()["detail"]) == (
        "cannot_disable_self", "Cannot disable your own membership")
    assert client.get("/v1/team/members", headers=headers).status_code == 200


def test_mutual_legacy_disables_keep_one_legacy_admin(client, operator_headers, monkeypatch):
    from app.api.v1.endpoints import team

    org = create_org(client, operator_headers)
    callers = {user: legacy_admin(org, user) for user in ("legacy_admin", "other_admin")}
    targets = {"legacy_admin": "other_admin", "other_admin": "legacy_admin"}
    ready = Barrier(2, timeout=5)
    original = team.update_team_member

    def update_together(**kwargs):
        # Each admin passed authentication before either disable starts.
        ready.wait()
        return original(**kwargs)

    monkeypatch.setattr(team, "update_team_member", update_together)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda user: patch(
            client, callers[user], membership_id(org, targets[user]), {"is_active": False}), callers))
    assert sorted(response.status_code for response in responses) == [200, 409]
    denied = next(response for response in responses if response.status_code == 409)
    assert (denied.json()["error_code"], denied.json()["detail"]) == (
        "last_org_admin", "Cannot disable the last active org admin")
    with SessionLocal() as db:
        active = db.scalars(select(MembershipModel.id).where(
            MembershipModel.organization_id == org["organization_id"],
            MembershipModel.role == "admin", MembershipModel.is_active.is_(True),
        )).all()
    assert len(active) == 1


def test_legacy_admin_disables_another_legacy_admin(client, operator_headers):
    org = create_org(client, operator_headers)
    headers = legacy_admin(org)
    legacy_admin(org, "other_admin")
    response = patch(client, headers, membership_id(org, "other_admin"), {"is_active": False})
    assert response.status_code == 200, response.text
    assert response.json()["is_active"] is False


def test_legacy_disable_bumps_auth_version_and_revokes_setup_links(client, operator_headers):
    org = create_org(client, operator_headers)
    first = add_staff(client, operator_headers, org)
    first_admin = bearer(complete(client, first))
    add_staff(client, operator_headers, org, "second@acme.example")
    pending = add_staff(client, operator_headers, org, "staff@acme.example", "org_staff")
    headers = legacy_admin(org)
    for link in (first, pending):
        assert patch(client, headers, link["membership_id"], {"is_active": False}).status_code == 200
        reenabled = patch(client, headers, link["membership_id"], {"is_active": True})
        assert reenabled.status_code == 200, reenabled.text
        assert reenabled.json()["is_active"] is True
    # Re-enable keeps the disable effects: old tokens and old setup links stay refused.
    assert client.get("/v1/auth/session", headers=first_admin).status_code == 401
    assert complete(client, pending).status_code == 410
    with SessionLocal() as db:
        assert db.get(MembershipModel, first["membership_id"]).auth_version == 2
        assert db.get(MembershipModel, pending["membership_id"]).auth_version == 1
        tokens = db.scalars(select(StaffSetupTokenModel).where(
            StaffSetupTokenModel.membership_id == pending["membership_id"])).all()
        assert [token.revoked_at is not None for token in tokens] == [True]


def test_concurrent_legacy_disables_keep_one_org_admin(client, operator_headers, monkeypatch):
    from app.api.v1.endpoints import team

    org = create_org(client, operator_headers)
    links = [add_staff(client, operator_headers, org, f"admin{i}@acme.example") for i in range(2)]
    headers = legacy_admin(org)
    ready = Barrier(2, timeout=5)
    original = team.update_team_member

    def update_together(**kwargs):
        # Both requests have passed authentication before either update starts.
        ready.wait()
        return original(**kwargs)

    monkeypatch.setattr(team, "update_team_member", update_together)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(
            lambda link: patch(client, headers, link["membership_id"], {"is_active": False}), links))
    assert sorted(response.status_code for response in responses) == [200, 409]
    denied = next(response for response in responses if response.status_code == 409)
    assert denied.json()["error_code"] == "last_org_admin"
    with SessionLocal() as db:
        active = db.scalars(select(MembershipModel.id).where(
            MembershipModel.organization_id == org["organization_id"],
            MembershipModel.role == "org_admin", MembershipModel.is_active.is_(True),
        )).all()
    assert len(active) == 1


def test_setup_completion_waits_for_legacy_update(client, operator_headers, monkeypatch):
    import sys

    from app.api.v1.endpoints import team

    org = create_org(client, operator_headers)
    link = add_staff(client, operator_headers, org, "staff@acme.example", "org_staff")
    headers = legacy_admin(org)
    service = sys.modules[team.update_team_member.__module__]
    original_role_check = service._require_staff_role
    pool = ThreadPoolExecutor(max_workers=1)
    setups = []

    def lock_waiters():
        with SessionLocal() as db:
            return db.scalar(text(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND wait_event_type = 'Lock' AND query LIKE '%memberships%'"
            ))

    def complete_setup_meanwhile(role):
        # The update has read the member; setup completion runs before it writes.
        setups.append(pool.submit(complete, client, link))
        deadline = monotonic() + 10
        while monotonic() < deadline and not setups[0].done() and not lock_waiters():
            sleep(0.01)
        return original_role_check(role)

    monkeypatch.setattr(service, "_require_staff_role", complete_setup_meanwhile)
    try:
        response = patch(client, headers, link["membership_id"], {"role": "hiring_manager"})
        assert response.status_code == 200, response.text
        # Setup waits for the update's membership lock, then finds no portal member.
        # Before the fix it succeeded and the update's stale snapshot erased its password.
        assert setups[0].result(timeout=10).status_code == 404
    finally:
        pool.shutdown(wait=True)
    with SessionLocal() as db:
        member = db.get(MembershipModel, link["membership_id"])
        assert (member.role, member.password_hash, member.auth_version) == ("hiring_manager", None, 0)
