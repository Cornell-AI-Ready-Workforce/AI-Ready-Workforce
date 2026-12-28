"""SSO auto-provision refuses disabled members and users and provisions one membership per user and tenant."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, Lock, Thread
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.identity import MembershipModel, UserIdentityModel
from app.repositories.store import store
from app.services import sso as sso_module
from app.services.org_directory import ensure_membership, ensure_user
from app.services.sso import oidc as oidc_module
from test_phase_2b_2_sso import _managed_oidc_secret as _managed_oidc_secret
from test_phase_2b_2_sso import _IDP_ISSUER, _id_token, _set_sso_config

SSO_USER = f"sso:{_IDP_ISSUER}:user-from-idp"


def memberships():
    with SessionLocal() as db:
        return db.execute(
            select(MembershipModel.role, MembershipModel.is_active, MembershipModel.auth_version).where(
                MembershipModel.organization_id == "tenant_a", MembershipModel.user_id == SSO_USER
            )
        ).all()


def test_auto_provision_refuses_a_disabled_member(client, admin_headers, monkeypatch) -> None:
    _set_sso_config(client, admin_headers, auto_provision=True)
    ensure_user(SSO_USER, email="user@partner.com")
    ensure_membership(organization_id="tenant_a", user_id=SSO_USER, role="hiring_manager", is_active=False)
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module, "exchange_code_for_tokens", lambda **kwargs: {"id_token": _id_token(nonce=state.nonce)}
    )

    try:
        sso_module.complete_login(jti=state.jti, code="x", tenant_id="tenant_a")
    except sso_module.SSOError as exc:
        refusal = str(exc)
    else:
        refusal = None

    assert memberships() == [("hiring_manager", False, 0)]
    assert refusal == "user is not an active member of this tenant"


@pytest.mark.parametrize("user_exists", [False, True])
def test_concurrent_first_logins_provision_one_membership(client, admin_headers, monkeypatch, user_exists) -> None:
    _set_sso_config(client, admin_headers, auto_provision=True)
    if user_exists:
        # A user who belongs to another tenant has a users row but no membership here.
        ensure_user(SSO_USER, email="user@partner.com")
    states = [sso_module.start_login(tenant_id="tenant_a") for _ in range(2)]
    nonces = {state.jti: state.nonce for state in states}
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {"id_token": _id_token(nonce=next(
            nonce for jti, nonce in nonces.items() if kwargs["code"] == jti
        ))},
    )
    original_lookup = oidc_module.get_active_membership
    both_looked_up = Barrier(2, timeout=5)
    first_calls = []
    calls_lock = Lock()

    def lookup_together(*args):
        result = original_lookup(*args)
        with calls_lock:
            first_calls.append(None)
            wait = len(first_calls) <= 2
        if wait:
            # Both callbacks have found no active membership before either provisions.
            both_looked_up.wait()
        return result

    monkeypatch.setattr(oidc_module, "get_active_membership", lookup_together)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(
            lambda state: sso_module.complete_login(jti=state.jti, code=state.jti, tenant_id="tenant_a"), states
        ))

    assert {result.user_id for result in results} == {SSO_USER}
    assert memberships() == [("hiring_specialist", True, 0)]


@pytest.mark.parametrize("user_exists", [False, True])
def test_provisioning_holds_one_connection_under_the_organization_lock(client, user_exists) -> None:
    from sqlalchemy import event

    from app.db.session import engine
    from app.services.sso.provisioning import provision_membership

    if user_exists:
        ensure_user(SSO_USER, email="user@partner.com")
    held, peak = [0], [0]

    def checkout(*_):
        held[0] += 1
        peak[0] = max(peak[0], held[0])

    def checkin(*_):
        held[0] -= 1

    event.listen(engine, "checkout", checkout)
    event.listen(engine, "checkin", checkin)
    try:
        # A second checkout while the lock is held lets lock waiters drain the pool.
        membership = provision_membership(organization_id="tenant_a", user_id=SSO_USER, email="user@partner.com",
                                          display_name="User", role="hiring_specialist", issuer=_IDP_ISSUER)
    finally:
        event.remove(engine, "checkout", checkout)
        event.remove(engine, "checkin", checkin)
    assert membership is not None
    assert peak[0] == 1


def sso_audits():
    return [entry for entry in store.audit_logs if entry["action"] in {"sso_auto_provision", "sso_account_link"}]


def callback(client, monkeypatch, **claims):
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module, "exchange_code_for_tokens", lambda **kwargs: {"id_token": _id_token(nonce=state.nonce, **claims)}
    )
    return client.get("/v1/auth/sso/tenant_a/callback", params={"code": "x", "state": state.jti})


def test_auto_provision_refuses_a_globally_disabled_user(client, admin_headers, monkeypatch) -> None:
    _set_sso_config(client, admin_headers, auto_provision=True)
    user_before = ensure_user(SSO_USER, email="user@partner.com", display_name="Old Name", is_active=False)

    response = callback(client, monkeypatch)

    assert (response.status_code, response.json()["detail"]) == (400, "user is not an active member of this tenant")
    assert store.users[SSO_USER] == user_before
    assert memberships() == []
    assert sso_audits() == []


def test_linked_identity_refuses_a_globally_disabled_user(client, admin_headers, monkeypatch) -> None:
    _set_sso_config(client, admin_headers, auto_provision=True)
    invited_user_id = "invite:" + "e" * 64
    user_before = ensure_user(invited_user_id, email="user@partner.com", is_active=False)
    with SessionLocal.begin() as db:
        db.add(UserIdentityModel(id=str(uuid4()), user_id=invited_user_id, provider_identity=SSO_USER))

    response = callback(client, monkeypatch)

    assert (response.status_code, response.json()["detail"]) == (400, "user is not an active member of this tenant")
    assert store.users[invited_user_id] == user_before
    assert not any(member["user_id"] == invited_user_id for member in store.memberships.values())
    assert sso_audits() == []


def test_first_link_refuses_a_user_disabled_before_the_link(client, admin_headers, monkeypatch) -> None:
    # The link transaction reads the user FOR UPDATE and refuses before the alias and audit writes.
    _set_sso_config(client, admin_headers, auto_provision=True)
    invited_user_id = "invite:" + "b" * 64
    ensure_user(invited_user_id, email="user@partner.com", is_active=False)
    ensure_membership(organization_id="tenant_a", user_id=invited_user_id, role="hiring_manager")

    response = callback(client, monkeypatch)

    assert response.status_code == 400
    assert "inactive invite account" in response.json()["detail"]
    with SessionLocal() as db:
        assert db.scalar(select(UserIdentityModel)) is None
    assert sso_audits() == []


@pytest.mark.parametrize("auto_provision", [True, False])
@pytest.mark.parametrize("linked", [False, True])
def test_repeat_login_refuses_a_globally_disabled_member(client, admin_headers, monkeypatch, linked, auto_provision) -> None:
    _set_sso_config(client, admin_headers, auto_provision=auto_provision)
    user_id = "invite:" + "a" * 64 if linked else SSO_USER
    user_before = ensure_user(user_id, email="user@partner.com", is_active=False)
    ensure_membership(organization_id="tenant_a", user_id=user_id, role="hiring_manager")
    if linked:
        with SessionLocal.begin() as db:
            db.add(UserIdentityModel(id=str(uuid4()), user_id=user_id, provider_identity=SSO_USER))

    members_before = [member for member in store.memberships.values() if member["user_id"] == user_id]

    response = callback(client, monkeypatch)

    assert response.status_code == 400
    assert response.json()["detail"] == "user is not an active member of this tenant"
    assert "access_token" not in response.json()
    assert store.users[user_id] == user_before
    assert [member for member in store.memberships.values() if member["user_id"] == user_id] == members_before
    assert sso_audits() == []


def test_a_global_disable_waits_for_the_provisioning_commit(client, admin_headers, monkeypatch) -> None:
    from sqlalchemy import text

    from app.db.session import engine
    from app.services.sso import provisioning

    _set_sso_config(client, admin_headers, auto_provision=True)
    ensure_user(SSO_USER, email="user@partner.com")
    checked, release, errors = Event(), Event(), []
    normalize = provisioning._normalize_email

    def pause_after_the_check(email):
        # Runs after the locked user read and before the user, membership and audit writes.
        checked.set()
        assert release.wait(30)
        return normalize(email)

    monkeypatch.setattr(provisioning, "_normalize_email", pause_after_the_check)
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module, "exchange_code_for_tokens", lambda **kwargs: {"id_token": _id_token(nonce=state.nonce)}
    )

    def run(target):
        try:
            target()
        except BaseException as exc:  # Re-raised in the test thread below.
            errors.append(exc)

    login = Thread(target=run, args=(lambda: sso_module.complete_login(jti=state.jti, code="x", tenant_id="tenant_a"),))
    login.start()
    assert checked.wait(30)
    disable_pid = []

    def disable():
        with engine.begin() as conn:
            disable_pid.append(conn.scalar(text("SELECT pg_backend_pid()")))
            conn.execute(text("UPDATE users SET is_active = false, updated_at = '2001-01-01T00:00:00Z' WHERE id = :u"),
                         {"u": SSO_USER})

    disabler = Thread(target=run, args=(disable,))
    disabler.start()
    try:
        deadline = time.monotonic() + 30
        # Autocommit: PostgreSQL keeps one pg_stat_activity snapshot per transaction.
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            while not (disable_pid and conn.scalar(text("SELECT cardinality(pg_blocking_pids(:p)) > 0"),
                                                   {"p": disable_pid[0]})):
                assert disabler.is_alive(), f"the disable did not wait on the user row lock: {errors!r}"
                assert time.monotonic() < deadline, "the disable did not wait within 30 s"
                time.sleep(0.02)
    finally:
        release.set()
        login.join(30)
        disabler.join(30)

    assert not errors
    # The login committed first; the disable waited and landed after it.
    assert memberships() == [("hiring_specialist", True, 0)]
    assert [entry["action"] for entry in sso_audits()] == ["sso_auto_provision"]
    user = store.users[SSO_USER]
    assert (user["is_active"], user["updated_at"][:10]) == (False, "2001-01-01")


@pytest.mark.parametrize("user_exists", [False, True])
def test_auto_provision_writes_the_user_membership_and_audit(client, admin_headers, monkeypatch, user_exists) -> None:
    _set_sso_config(client, admin_headers, auto_provision=True)
    if user_exists:
        ensure_user(SSO_USER, email="old@partner.com", display_name="Old Name")

    response = callback(client, monkeypatch)

    assert response.status_code == 200, response.text
    user = store.users[SSO_USER]
    assert (user["email"], user["display_name"], user["is_active"]) == ("user@partner.com", "User From IdP", True)
    assert memberships() == [("hiring_specialist", True, 0)]
    [entry] = sso_audits()
    assert (entry["action"], entry["resource_type"]) == ("sso_auto_provision", "membership")
    assert entry["metadata"] == {
        "user_id": SSO_USER, "default_role": "hiring_specialist", "issuer": _IDP_ISSUER,
    }


@pytest.mark.parametrize("sub", ["user-from-idp", "user@partner.com"])
@pytest.mark.parametrize("path", ["auto_provision", "account_link"])
def test_sso_audit_rows_store_no_email_claim(client, admin_headers, monkeypatch, path, sub) -> None:
    _set_sso_config(client, admin_headers, auto_provision=True)
    provider_identity = f"sso:{_IDP_ISSUER}:{sub}"
    expected = {"user_id": provider_identity, "default_role": "hiring_specialist", "issuer": _IDP_ISSUER}
    if path == "account_link":
        user_id = "invite:" + "f" * 64
        ensure_user(user_id, email="user@partner.com")
        ensure_membership(organization_id="tenant_a", user_id=user_id, role="hiring_manager")
        expected = {"provider_identity": provider_identity, "issuer": _IDP_ISSUER, "linked_user_id": user_id}

    assert callback(client, monkeypatch, sub=sub).status_code == 200

    [entry] = sso_audits()
    assert entry["action"] == f"sso_{path}"
    # No email key and no value copied from the email claim. Known limit: an email-valued sub
    # is part of the user id and provider_identity (sso:<issuer>:<sub>), so the address is stored there.
    assert entry["metadata"] == expected
    assert "user@partner.com" not in entry["metadata"].values()
