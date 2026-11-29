"""Phase 2B.2 — OIDC SSO handshake.

Service-level tests with a synthetic IdP (signs ID tokens with PyJWT
against a private key the test owns). Covers:

* PKCE state generation & storage.
* Authorize-URL build.
* Callback exchange — happy path issues a AI-Ready Workforce session token.
* Auto-provision creates a `users` row + `memberships` row on first
  login when ``sso_config.auto_provision=true``.
* Replay (consumed state), expiry, nonce mismatch, signature mismatch,
  audience mismatch — every one rejects the exchange with no membership
  side-effects.
* `AIW_DEV_PORTAL_ENABLED` flag — when False, the dev-portal endpoints
  refuse and the SSO endpoints are the only auth path.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.utils import base64url_encode
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import issue_access_token
from app.db.session import SessionLocal
from app.models.identity import UserIdentityModel
from app.services import sso as sso_module
from app.services.org_directory import (
    ensure_membership,
    ensure_organization,
    ensure_user,
)
from app.services.sso import oidc as oidc_module
from app.repositories.store import store


# ---------------------------------------------------------------------------
# Synthetic IdP
# ---------------------------------------------------------------------------


_IDP_HS_KEY = "test-idp-shared-secret-do-not-use-in-prod"
_IDP_ISSUER = "https://idp.example.test"
_IDP_AUDIENCE = "aiw-client-id"
_IDP_AUTHORIZATION_ENDPOINT = f"{_IDP_ISSUER}/authorize"
_IDP_TOKEN_ENDPOINT = f"{_IDP_ISSUER}/token"
_IDP_JWKS_URI = f"{_IDP_ISSUER}/.well-known/jwks.json"
_IDP_DISCOVERY_URL = f"{_IDP_ISSUER}/.well-known/openid-configuration"
_EMAIL_VERIFIED_ABSENT = object()


def _id_token(
    *,
    sub: str = "user-from-idp",
    email: str = "user@partner.com",
    name: str = "User From IdP",
    nonce: str,
    aud: str = _IDP_AUDIENCE,
    iss: str = _IDP_ISSUER,
    iat: int | None = None,
    exp_offset: int = 60,
    signing_key: str = _IDP_HS_KEY,
    email_verified: Any = _EMAIL_VERIFIED_ABSENT,
) -> str:
    now = iat if iat is not None else int(time.time())
    claims = {
        "sub": sub,
        "email": email,
        "name": name,
        "nonce": nonce,
        "aud": aud,
        "iss": iss,
        "iat": now,
        "exp": now + exp_offset,
    }
    if email_verified is not _EMAIL_VERIFIED_ABSENT:
        claims["email_verified"] = email_verified
    return jwt.encode(
        claims,
        signing_key,
        algorithm="HS256",
    )


def _rsa_jwk_pair(*, kid: str = "test-rs256-key") -> tuple[Any, dict[str, Any]]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_numbers = private_key.public_key().public_numbers()

    def _b64_int(value: int) -> str:
        width = max(1, (value.bit_length() + 7) // 8)
        return base64url_encode(value.to_bytes(width, "big")).decode("ascii")

    return private_key, {
        "kty": "RSA",
        "use": "sig",
        "kid": kid,
        "alg": "RS256",
        "n": _b64_int(public_numbers.n),
        "e": _b64_int(public_numbers.e),
    }


def _rs_id_token(
    *,
    private_key: Any,
    kid: str,
    nonce: str,
    sub: str = "user-from-idp",
    email: str = "user@partner.com",
    name: str = "User From IdP",
    aud: str = _IDP_AUDIENCE,
    iss: str = _IDP_ISSUER,
    iat: int | None = None,
    exp_offset: int = 60,
) -> str:
    now = iat if iat is not None else int(time.time())
    return jwt.encode(
        {
            "sub": sub,
            "email": email,
            "name": name,
            "nonce": nonce,
            "aud": aud,
            "iss": iss,
            "iat": now,
            "exp": now + exp_offset,
        },
        private_key,
        algorithm="RS256",
        headers={"kid": kid},
    )


def _set_sso_config(
    client,
    admin_headers,
    *,
    auto_provision: bool = True,
    default_role: str = "hiring_specialist",
) -> None:
    response = client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={
            "sso_config": {
                "provider": "oidc",
                "issuer": _IDP_ISSUER,
                "authorization_endpoint": _IDP_AUTHORIZATION_ENDPOINT,
                "token_endpoint": _IDP_TOKEN_ENDPOINT,
                "client_id": _IDP_AUDIENCE,
                "client_secret_ref": "AIW_TEST_OIDC_CLIENT_SECRET",
                "id_token_signing_secret": _IDP_HS_KEY,
                "redirect_uri": "http://localhost:3000/sso/callback",
                "auto_provision": auto_provision,
                "default_role": default_role,
            }
        },
    )
    assert response.status_code == 200, response.text


def _set_rs256_sso_config(client, admin_headers) -> None:
    response = client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={
            "sso_config": {
                "provider": "oidc",
                "issuer": _IDP_ISSUER,
                "authorization_endpoint": _IDP_AUTHORIZATION_ENDPOINT,
                "token_endpoint": _IDP_TOKEN_ENDPOINT,
                "jwks_uri": _IDP_JWKS_URI,
                "id_token_algorithms": ["RS256"],
                "client_id": _IDP_AUDIENCE,
                "client_secret_ref": "AIW_TEST_OIDC_CLIENT_SECRET",
                "redirect_uri": "http://localhost:3000/sso/callback",
                "auto_provision": True,
                "default_role": "hiring_specialist",
            }
        },
    )
    assert response.status_code == 200, response.text


def _set_discovery_sso_config(client, admin_headers) -> None:
    response = client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={
            "sso_config": {
                "provider": "oidc",
                "issuer": _IDP_ISSUER,
                "discovery_url": _IDP_DISCOVERY_URL,
                "client_id": _IDP_AUDIENCE,
                "client_secret_ref": "AIW_TEST_OIDC_CLIENT_SECRET",
                "redirect_uri": "http://localhost:3000/sso/callback",
                "auto_provision": True,
                "default_role": "hiring_specialist",
            }
        },
    )
    assert response.status_code == 200, response.text


def _discovery_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "issuer": _IDP_ISSUER,
        "authorization_endpoint": _IDP_AUTHORIZATION_ENDPOINT,
        "token_endpoint": _IDP_TOKEN_ENDPOINT,
        "jwks_uri": _IDP_JWKS_URI,
        "id_token_signing_alg_values_supported": ["RS256"],
    }
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------------------
# Service-level tests
# ---------------------------------------------------------------------------


def test_start_returns_authorize_url_with_pkce_and_state(client, admin_headers) -> None:
    _set_sso_config(client, admin_headers)
    state = sso_module.start_login(
        tenant_id="tenant_a", redirect_after_path="/dashboard"
    )
    parts = urlsplit(state.authorize_url)
    qs = parse_qs(parts.query)
    assert parts.scheme == "https"
    assert qs["client_id"] == [_IDP_AUDIENCE]
    assert qs["response_type"] == ["code"]
    assert qs["scope"] == ["openid email profile"]
    assert qs["code_challenge_method"] == ["S256"]
    assert len(qs["code_challenge"][0]) >= 43  # base64url of 32 bytes
    assert qs["state"] == [state.jti]
    assert len(qs["nonce"][0]) >= 16


def test_start_persists_state_with_short_ttl(client, admin_headers) -> None:
    _set_sso_config(client, admin_headers)
    state = sso_module.start_login(tenant_id="tenant_a")
    row = store.sso_state[state.jti]
    assert row["tenant_id"] == "tenant_a"
    assert row["consumed_at"] is None
    assert row["nonce"]
    assert row["code_verifier"]


def test_start_normalizes_protocol_relative_redirect_path(client, admin_headers) -> None:
    _set_sso_config(client, admin_headers)
    state = sso_module.start_login(
        tenant_id="tenant_a", redirect_after_path="//evil.example/phish"
    )
    row = store.sso_state[state.jti]

    assert row["redirect_after_path"] == "/dashboard"


def test_start_prunes_this_tenants_expired_state_rows(client, admin_headers) -> None:
    _set_sso_config(client, admin_headers)
    # An abandoned handshake leaves a row the callback never consumes; only its
    # TTL passes. A negative TTL persists an already-expired row to stand in for
    # one whose window has elapsed.
    expired = sso_module.start_login(tenant_id="tenant_a", ttl_seconds=-1)
    assert store.sso_state.get(expired.jti) is not None
    # The next start opportunistically purges the tenant's expired rows so
    # sso_state cannot grow without bound (audit #9).
    fresh = sso_module.start_login(tenant_id="tenant_a")
    assert store.sso_state.get(expired.jti) is None
    assert store.sso_state.get(fresh.jti) is not None


def test_callback_happy_path_issues_session_token_and_provisions_user(
    client, admin_headers, monkeypatch
) -> None:
    _set_sso_config(client, admin_headers, auto_provision=True)
    state = sso_module.start_login(tenant_id="tenant_a")

    def fake_exchange(*, token_endpoint, code, code_verifier, client_id,
                      client_secret, redirect_uri):
        return {
            "id_token": _id_token(nonce=state.nonce),
            "access_token": "idp-access-token",
            "token_type": "Bearer",
        }

    monkeypatch.setattr(oidc_module, "exchange_code_for_tokens", fake_exchange)

    result = sso_module.complete_login(
        jti=state.jti, code="auth-code-from-idp", tenant_id="tenant_a"
    )
    assert result.access_token  # signed AI-Ready Workforce JWT
    assert result.user_id
    assert result.organization_id == "tenant_a"
    assert result.redirect_after_path  # carried through

    # User auto-provisioned + membership exists with the configured role.
    user = store.users[result.user_id]
    assert user["email"] == "user@partner.com"
    memberships = [
        m
        for m in store.memberships.values()
        if m["organization_id"] == "tenant_a" and m["user_id"] == result.user_id
    ]
    assert memberships and memberships[0]["role"] == "hiring_specialist"

    # State is consumed (replay protection).
    row = store.sso_state[state.jti]
    assert row["consumed_at"] is not None
    headers = {"Authorization": "Bearer " + result.access_token}
    assert client.get("/v1/auth/session", headers=headers).status_code == 200
    from app.models.identity import MembershipModel
    with SessionLocal.begin() as db:
        member = db.get(MembershipModel, memberships[0]["id"])
        member.auth_version += 1
    assert client.get("/v1/auth/session", headers=headers).status_code == 401
    renewed = issue_access_token(role="hiring_specialist", user_id=result.user_id, tenant_id="tenant_a")
    with SessionLocal.begin() as db:
        db.get(MembershipModel, memberships[0]["id"]).is_active = False
    assert client.get("/v1/auth/session", headers={"Authorization": "Bearer " + renewed.access_token}).status_code == 401


def test_callback_accepts_rs256_id_token_from_jwks(
    client, admin_headers, monkeypatch
) -> None:
    _set_rs256_sso_config(client, admin_headers)
    private_key, jwk = _rsa_jwk_pair()
    state = sso_module.start_login(tenant_id="tenant_a")

    monkeypatch.setattr(
        oidc_module,
        "fetch_jwks",
        lambda jwks_uri: {"keys": [jwk]},
    )
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {
            "id_token": _rs_id_token(
                private_key=private_key,
                kid=str(jwk["kid"]),
                nonce=state.nonce,
            )
        },
    )

    result = sso_module.complete_login(
        jti=state.jti, code="auth-code-from-idp", tenant_id="tenant_a"
    )

    assert result.access_token
    assert result.email == "user@partner.com"
    assert result.organization_id == "tenant_a"


def test_callback_rejects_email_owned_by_different_user(
    client, admin_headers, monkeypatch
) -> None:
    _set_sso_config(client, admin_headers, auto_provision=True)
    ensure_user(
        "existing-user",
        email="user@partner.com",
        display_name="Existing User",
    )
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {"id_token": _id_token(nonce=state.nonce)},
    )

    with pytest.raises(sso_module.SSOError, match="email.*different user"):
        sso_module.complete_login(
            jti=state.jti,
            code="auth-code-from-idp",
            tenant_id="tenant_a",
        )


def test_callback_links_invite_identity_and_preserves_membership(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _set_sso_config(client, admin_headers, auto_provision=True)
    invited_user_id = "invite:" + "a" * 64
    ensure_user(
        invited_user_id,
        email="user@partner.com",
        display_name="Invited User",
    )
    membership = ensure_membership(
        organization_id="tenant_a",
        user_id=invited_user_id,
        role="hiring_manager",
    )
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {"id_token": _id_token(nonce=state.nonce)},
    )

    result = sso_module.complete_login(
        jti=state.jti,
        code="auth-code-from-idp",
        tenant_id="tenant_a",
    )

    provider_identity = f"sso:{_IDP_ISSUER}:user-from-idp"
    assert result.user_id == invited_user_id
    assert result.role == "hiring_manager"
    token_claims = jwt.decode(result.access_token, options={"verify_signature": False})
    assert token_claims["sub"] == invited_user_id
    assert store.memberships[membership["id"]]["role"] == "hiring_manager"
    with SessionLocal() as db:
        alias = db.execute(
            text(
                "SELECT user_id, provider_identity "
                "FROM user_identities WHERE provider_identity = :provider_identity"
            ),
            {"provider_identity": provider_identity},
        ).mappings().one()
    assert dict(alias) == {
        "user_id": invited_user_id,
        "provider_identity": provider_identity,
    }
    link_audits = [
        entry
        for entry in store.audit_logs
        if entry["action"] == "sso_account_link"
    ]
    assert len(link_audits) == 1
    assert link_audits[0]["resource_type"] == "user"
    assert link_audits[0]["resource_id"] == invited_user_id
    assert link_audits[0]["metadata"] == {
        "provider_identity": provider_identity,
        "issuer": _IDP_ISSUER,
        "linked_user_id": invited_user_id,
    }


def test_callback_rejects_invite_identity_owned_only_by_another_tenant(
    client,
    monkeypatch,
) -> None:
    ensure_organization("tenant_a")
    ensure_organization("tenant_b")
    ensure_user("tenant-b-admin", email="tenant-b-admin@fixtures.test")
    ensure_membership(organization_id="tenant_b", user_id="tenant-b-admin", role="admin")
    tenant_b_headers = {
        "Authorization": (
            "Bearer "
            + issue_access_token(
                role="admin",
                user_id="tenant-b-admin",
                tenant_id="tenant_b",
            ).access_token
        )
    }
    _set_sso_config(client, tenant_b_headers, auto_provision=True)
    invited_user_id = "invite:" + "9" * 64
    ensure_user(
        invited_user_id,
        email="tenant-a-only@partner.com",
        display_name="Tenant A Invitee",
    )
    tenant_a_membership = ensure_membership(
        organization_id="tenant_a",
        user_id=invited_user_id,
        role="hiring_manager",
    )
    memberships_before = {
        membership_id: dict(payload)
        for membership_id, payload in store.memberships.items()
    }
    state = sso_module.start_login(tenant_id="tenant_b")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {
            "id_token": _id_token(
                nonce=state.nonce,
                email="tenant-a-only@partner.com",
            )
        },
    )

    with pytest.raises(
        sso_module.SSOError,
        match="this organization has not invited",
    ):
        sso_module.complete_login(
            jti=state.jti,
            code="auth-code",
            tenant_id="tenant_b",
        )

    provider_identity = f"sso:{_IDP_ISSUER}:user-from-idp"
    with SessionLocal() as db:
        assert db.scalar(
            select(UserIdentityModel).where(
                UserIdentityModel.provider_identity == provider_identity
            )
        ) is None
    assert {
        membership_id: dict(payload)
        for membership_id, payload in store.memberships.items()
    } == memberships_before
    assert str(tenant_a_membership["id"]) in memberships_before
    assert not any(
        membership["organization_id"] == "tenant_b"
        and membership["user_id"] == invited_user_id
        for membership in store.memberships.values()
    )
    assert not any(
        entry["action"] in {"sso_account_link", "sso_auto_provision"}
        for entry in store.audit_logs
    )


def test_callback_reverifies_invite_membership_before_link_commit(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _set_sso_config(client, admin_headers, auto_provision=True)
    invited_user_id = "invite:" + "6" * 64
    ensure_user(invited_user_id, email="deactivated-race@partner.com")
    membership = ensure_membership(
        organization_id="tenant_a",
        user_id=invited_user_id,
        role="hiring_manager",
    )
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {
            "id_token": _id_token(
                nonce=state.nonce,
                email="deactivated-race@partner.com",
            )
        },
    )
    original_get_active_membership = oidc_module.get_active_membership
    deactivated = False

    def deactivate_after_precheck(
        organization_id: str,
        user_id: str,
    ) -> dict[str, object] | None:
        nonlocal deactivated
        active_membership = original_get_active_membership(
            organization_id,
            user_id,
        )
        if active_membership is not None and not deactivated:
            deactivated = True
            store.memberships[str(membership["id"])] = {
                **active_membership,
                "is_active": False,
            }
        return active_membership

    monkeypatch.setattr(
        oidc_module,
        "get_active_membership",
        deactivate_after_precheck,
    )

    with pytest.raises(
        sso_module.SSOError,
        match="this organization has not invited",
    ):
        sso_module.complete_login(
            jti=state.jti,
            code="auth-code",
            tenant_id="tenant_a",
        )

    assert deactivated is True
    with SessionLocal() as db:
        assert db.scalar(select(UserIdentityModel)) is None
    assert not any(
        entry["action"] == "sso_account_link"
        for entry in store.audit_logs
    )


def test_second_callback_uses_alias_after_idp_email_changes(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _set_sso_config(client, admin_headers, auto_provision=True)
    invited_user_id = "invite:" + "b" * 64
    ensure_user(invited_user_id, email="original@partner.com")
    ensure_membership(
        organization_id="tenant_a",
        user_id=invited_user_id,
        role="hiring_manager",
    )

    first_state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {
            "id_token": _id_token(
                nonce=first_state.nonce,
                email="original@partner.com",
            )
        },
    )
    first = sso_module.complete_login(
        jti=first_state.jti,
        code="first-code",
        tenant_id="tenant_a",
    )
    assert first.user_id == invited_user_id

    ensure_user("different-email-owner", email="changed@partner.com")
    second_state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {
            "id_token": _id_token(
                nonce=second_state.nonce,
                email="changed@partner.com",
            )
        },
    )

    second = sso_module.complete_login(
        jti=second_state.jti,
        code="second-code",
        tenant_id="tenant_a",
    )

    assert second.user_id == invited_user_id
    assert second.role == "hiring_manager"
    assert len(
        [entry for entry in store.audit_logs if entry["action"] == "sso_account_link"]
    ) == 1


@pytest.mark.parametrize(
    "email_verified",
    [False, 0, 1, "false", "true", None],
    ids=["false-bool", "zero", "one", "false-string", "true-string", "null"],
)
def test_callback_rejects_non_true_verified_invite_email_without_alias(
    client,
    admin_headers,
    monkeypatch,
    email_verified: Any,
) -> None:
    _set_sso_config(client, admin_headers, auto_provision=True)
    invited_user_id = "invite:" + "c" * 64
    ensure_user(invited_user_id, email="unverified@partner.com")
    ensure_membership(
        organization_id="tenant_a",
        user_id=invited_user_id,
        role="hiring_specialist",
    )
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {
            "id_token": _id_token(
                nonce=state.nonce,
                email="unverified@partner.com",
                email_verified=email_verified,
            )
        },
    )

    with pytest.raises(sso_module.SSOError, match="unverified email"):
        sso_module.complete_login(
            jti=state.jti,
            code="auth-code",
            tenant_id="tenant_a",
        )

    with SessionLocal() as db:
        assert db.scalar(
            select(UserIdentityModel).where(
                UserIdentityModel.provider_identity
                == f"sso:{_IDP_ISSUER}:user-from-idp"
            )
        ) is None


def test_callback_rejects_inactive_invite_user_without_alias(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _set_sso_config(client, admin_headers, auto_provision=True)
    invited_user_id = "invite:" + "d" * 64
    ensure_user(
        invited_user_id,
        email="inactive@partner.com",
        is_active=False,
    )
    ensure_membership(
        organization_id="tenant_a",
        user_id=invited_user_id,
        role="hiring_specialist",
    )
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {
            "id_token": _id_token(
                nonce=state.nonce,
                email="inactive@partner.com",
            )
        },
    )

    with pytest.raises(sso_module.SSOError, match="inactive invite account"):
        sso_module.complete_login(
            jti=state.jti,
            code="auth-code",
            tenant_id="tenant_a",
        )

    with SessionLocal() as db:
        assert db.scalar(select(UserIdentityModel)) is None


def test_callback_keeps_existing_collision_error_for_different_sso_owner(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _set_sso_config(client, admin_headers, auto_provision=True)
    ensure_user(
        "sso:https://other-idp.example.test:other-sub",
        email="collision@partner.com",
    )
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {
            "id_token": _id_token(
                nonce=state.nonce,
                email="collision@partner.com",
            )
        },
    )

    with pytest.raises(sso_module.SSOError) as raised:
        sso_module.complete_login(
            jti=state.jti,
            code="auth-code",
            tenant_id="tenant_a",
        )

    assert str(raised.value) == (
        "id_token email already belongs to a different user; "
        "disable auto-provision or resolve account linking before retrying"
    )


def test_callback_fresh_sso_user_does_not_create_alias(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _set_sso_config(client, admin_headers, auto_provision=True)
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {"id_token": _id_token(nonce=state.nonce)},
    )

    result = sso_module.complete_login(
        jti=state.jti,
        code="auth-code",
        tenant_id="tenant_a",
    )

    assert result.user_id == f"sso:{_IDP_ISSUER}:user-from-idp"
    with SessionLocal() as db:
        assert db.scalar(select(UserIdentityModel)) is None


@pytest.mark.parametrize("race_owner_matches", [True, False])
def test_callback_resolves_provider_identity_link_race(
    client,
    admin_headers,
    monkeypatch,
    race_owner_matches: bool,
) -> None:
    _set_sso_config(client, admin_headers, auto_provision=True)
    invited_user_id = "invite:" + "e" * 64
    other_user_id = "invite:" + "f" * 64
    ensure_user(invited_user_id, email="race@partner.com")
    ensure_membership(
        organization_id="tenant_a",
        user_id=invited_user_id,
        role="hiring_manager",
    )
    ensure_user(other_user_id, email="other-race@partner.com")
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {
            "id_token": _id_token(nonce=state.nonce, email="race@partner.com")
        },
    )
    provider_identity = f"sso:{_IDP_ISSUER}:user-from-idp"
    original_email_lookup = oidc_module._user_id_for_email

    def insert_racing_alias(email: str) -> str | None:
        email_owner_id = original_email_lookup(email)
        with SessionLocal() as db:
            db.add(
                UserIdentityModel(
                    id=str(uuid4()),
                    user_id=(
                        invited_user_id if race_owner_matches else other_user_id
                    ),
                    provider_identity=provider_identity,
                    created_at=datetime.now(timezone.utc),
                )
            )
            db.commit()
        return email_owner_id

    monkeypatch.setattr(
        oidc_module,
        "_user_id_for_email",
        insert_racing_alias,
    )

    if race_owner_matches:
        result = sso_module.complete_login(
            jti=state.jti,
            code="auth-code",
            tenant_id="tenant_a",
        )
        assert result.user_id == invited_user_id
    else:
        with pytest.raises(
            sso_module.SSOError,
            match="provider identity.*different user",
        ):
            sso_module.complete_login(
                jti=state.jti,
                code="auth-code",
                tenant_id="tenant_a",
            )


@pytest.mark.parametrize("race_owner_matches", [True, False])
def test_callback_resolves_provider_identity_link_flush_race(
    client,
    admin_headers,
    monkeypatch,
    race_owner_matches: bool,
) -> None:
    _set_sso_config(client, admin_headers, auto_provision=True)
    invited_user_id = "invite:" + "7" * 64
    other_user_id = "invite:" + "8" * 64
    ensure_user(invited_user_id, email="flush-race@partner.com")
    ensure_membership(
        organization_id="tenant_a",
        user_id=invited_user_id,
        role="hiring_manager",
    )
    ensure_user(other_user_id, email="other-flush-race@partner.com")
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {
            "id_token": _id_token(
                nonce=state.nonce,
                email="flush-race@partner.com",
            )
        },
    )
    provider_identity = f"sso:{_IDP_ISSUER}:user-from-idp"
    original_flush = Session.flush
    race_inserted = False

    def flush_with_concurrent_alias(
        db: Session,
        objects: Any = None,
    ) -> None:
        nonlocal race_inserted
        linking_alias = next(
            (
                row
                for row in db.new
                if isinstance(row, UserIdentityModel)
                and row.provider_identity == provider_identity
            ),
            None,
        )
        if linking_alias is not None and not race_inserted:
            race_inserted = True
            db.rollback()
            with SessionLocal() as racing_db:
                racing_db.add(
                    UserIdentityModel(
                        id=str(uuid4()),
                        user_id=(
                            invited_user_id
                            if race_owner_matches
                            else other_user_id
                        ),
                        provider_identity=provider_identity,
                        created_at=datetime.now(timezone.utc),
                    )
                )
                original_flush(racing_db)
                racing_db.commit()
            raise IntegrityError(
                "simulated concurrent provider identity insert",
                {},
                RuntimeError("unique provider identity"),
            )
        original_flush(db, objects)

    monkeypatch.setattr(Session, "flush", flush_with_concurrent_alias)

    if race_owner_matches:
        result = sso_module.complete_login(
            jti=state.jti,
            code="auth-code",
            tenant_id="tenant_a",
        )
        assert result.user_id == invited_user_id
    else:
        with pytest.raises(
            sso_module.SSOError,
            match="provider identity.*different user",
        ):
            sso_module.complete_login(
                jti=state.jti,
                code="auth-code",
                tenant_id="tenant_a",
            )

    assert race_inserted is True
    with SessionLocal() as db:
        assert db.scalar(
            select(UserIdentityModel.user_id).where(
                UserIdentityModel.provider_identity == provider_identity
            )
        ) == (
            invited_user_id if race_owner_matches else other_user_id
        )


def test_start_uses_oidc_discovery_metadata(
    client, admin_headers, monkeypatch
) -> None:
    _set_discovery_sso_config(client, admin_headers)
    monkeypatch.setattr(
        oidc_module,
        "fetch_openid_configuration",
        lambda discovery_url: _discovery_payload(),
    )

    state = sso_module.start_login(tenant_id="tenant_a")

    location = urlsplit(state.authorize_url)
    assert f"{location.scheme}://{location.netloc}{location.path}" == _IDP_AUTHORIZATION_ENDPOINT
    assert parse_qs(location.query)["client_id"] == [_IDP_AUDIENCE]


def test_discovery_issuer_mismatch_rejects_tenant_config(
    client, admin_headers, monkeypatch
) -> None:
    _set_discovery_sso_config(client, admin_headers)
    monkeypatch.setattr(
        oidc_module,
        "fetch_openid_configuration",
        lambda discovery_url: _discovery_payload(issuer="https://evil.example.test"),
    )

    with pytest.raises(sso_module.SSOError, match="issuer"):
        sso_module.start_login(tenant_id="tenant_a")


def test_discovery_callback_uses_discovered_token_and_jwks(
    client, admin_headers, monkeypatch
) -> None:
    _set_discovery_sso_config(client, admin_headers)
    private_key, jwk = _rsa_jwk_pair()
    monkeypatch.setattr(
        oidc_module,
        "fetch_openid_configuration",
        lambda discovery_url: _discovery_payload(),
    )
    state = sso_module.start_login(tenant_id="tenant_a")

    monkeypatch.setattr(
        oidc_module,
        "fetch_jwks",
        lambda jwks_uri: {"keys": [jwk]},
    )

    def fake_exchange(**kwargs):
        assert kwargs["token_endpoint"] == _IDP_TOKEN_ENDPOINT
        return {
            "id_token": _rs_id_token(
                private_key=private_key,
                kid=str(jwk["kid"]),
                nonce=state.nonce,
            )
        }

    monkeypatch.setattr(oidc_module, "exchange_code_for_tokens", fake_exchange)

    result = sso_module.complete_login(
        jti=state.jti, code="auth-code-from-idp", tenant_id="tenant_a"
    )

    assert result.access_token
    assert result.email == "user@partner.com"
    assert result.organization_id == "tenant_a"


def test_jwks_config_rejects_hs256_id_token(
    client, admin_headers, monkeypatch
) -> None:
    _set_rs256_sso_config(client, admin_headers)
    _private_key, jwk = _rsa_jwk_pair()
    state = sso_module.start_login(tenant_id="tenant_a")

    monkeypatch.setattr(
        oidc_module,
        "fetch_jwks",
        lambda jwks_uri: {"keys": [jwk]},
    )
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {"id_token": _id_token(nonce=state.nonce)},
    )

    with pytest.raises(sso_module.SSOError):
        sso_module.complete_login(
            jti=state.jti, code="auth-code-from-idp", tenant_id="tenant_a"
        )


def test_callback_rejects_replayed_state(client, admin_headers, monkeypatch) -> None:
    _set_sso_config(client, admin_headers)
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {"id_token": _id_token(nonce=state.nonce)},
    )

    sso_module.complete_login(
        jti=state.jti, code="x", tenant_id="tenant_a"
    )
    with pytest.raises(sso_module.SSOError):
        sso_module.complete_login(
            jti=state.jti, code="x", tenant_id="tenant_a"
        )


def test_callback_rejects_expired_state(client, admin_headers, monkeypatch) -> None:
    _set_sso_config(client, admin_headers)
    state = sso_module.start_login(tenant_id="tenant_a", ttl_seconds=1)
    monkeypatch.setattr(
        oidc_module,
        "_now",
        lambda: state.expires_at + timedelta(seconds=1),
    )
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {"id_token": _id_token(nonce=state.nonce)},
    )
    with pytest.raises(sso_module.SSOError):
        sso_module.complete_login(
            jti=state.jti, code="x", tenant_id="tenant_a"
        )


def test_callback_rejects_nonce_mismatch(client, admin_headers, monkeypatch) -> None:
    _set_sso_config(client, admin_headers)
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {"id_token": _id_token(nonce="bogus-nonce")},
    )
    with pytest.raises(sso_module.SSOError):
        sso_module.complete_login(
            jti=state.jti, code="x", tenant_id="tenant_a"
        )


@pytest.mark.filterwarnings("ignore::jwt.warnings.InsecureKeyLengthWarning")
def test_callback_rejects_bad_signature(client, admin_headers, monkeypatch) -> None:
    _set_sso_config(client, admin_headers)
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {
            "id_token": _id_token(nonce=state.nonce, signing_key="wrong-key"),
        },
    )
    with pytest.raises(sso_module.SSOError):
        sso_module.complete_login(
            jti=state.jti, code="x", tenant_id="tenant_a"
        )


def test_callback_rejects_wrong_audience(client, admin_headers, monkeypatch) -> None:
    _set_sso_config(client, admin_headers)
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {
            "id_token": _id_token(nonce=state.nonce, aud="some-other-client"),
        },
    )
    with pytest.raises(sso_module.SSOError):
        sso_module.complete_login(
            jti=state.jti, code="x", tenant_id="tenant_a"
        )


def test_callback_rejects_cross_tenant_state(
    client, admin_headers, monkeypatch
) -> None:
    """A state row issued for tenant_a must not be consumable on tenant_b."""
    _set_sso_config(client, admin_headers)
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {"id_token": _id_token(nonce=state.nonce)},
    )
    with pytest.raises(sso_module.SSOError):
        sso_module.complete_login(
            jti=state.jti, code="x", tenant_id="tenant_b"
        )


def test_callback_no_auto_provision_rejects_unknown_user(
    client, admin_headers, monkeypatch
) -> None:
    _set_sso_config(client, admin_headers, auto_provision=False)
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {"id_token": _id_token(nonce=state.nonce)},
    )
    with pytest.raises(sso_module.SSOError):
        sso_module.complete_login(
            jti=state.jti, code="x", tenant_id="tenant_a"
        )


@pytest.mark.parametrize("org_status", ["suspended", "archived"])
@pytest.mark.parametrize("existing_member", [True, False])
def test_callback_refuses_inactive_organization_before_provisioning_or_token(
    client, admin_headers, monkeypatch, org_status, existing_member
) -> None:
    from app.models.identity import MembershipModel, UserModel
    from app.models.organizations import OrganizationModel

    _set_sso_config(client, admin_headers, auto_provision=True)

    def callback():
        state = sso_module.start_login(tenant_id="tenant_a")
        monkeypatch.setattr(
            oidc_module, "exchange_code_for_tokens",
            lambda **kwargs: {"id_token": _id_token(nonce=state.nonce)},
        )
        return client.get("/v1/auth/sso/tenant_a/callback", params={"code": "x", "state": state.jti})

    if existing_member:
        assert callback().status_code == 200
    with SessionLocal.begin() as db:
        db.get(OrganizationModel, "tenant_a").status = org_status
    with SessionLocal() as db:
        before = (db.query(MembershipModel).count(), db.query(UserModel).count(), db.query(UserIdentityModel).count())
    minted = []
    monkeypatch.setattr(oidc_module, "issue_access_token", lambda **kwargs: minted.append(kwargs))

    refused = callback()

    assert refused.status_code == 403, refused.text
    assert refused.json()["error_code"] == f"organization_{org_status}"
    assert minted == []
    with SessionLocal() as db:
        assert (db.query(MembershipModel).count(), db.query(UserModel).count(), db.query(UserIdentityModel).count()) == before


def test_callback_token_minted_after_suspension_stays_revoked_after_reactivation(
    client, admin_headers, operator_headers, monkeypatch
) -> None:
    from app.models.identity import MembershipModel
    from app.services import org_portal

    _set_sso_config(client, admin_headers, auto_provision=True)
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module, "exchange_code_for_tokens", lambda **kwargs: {"id_token": _id_token(nonce=state.nonce)}
    )
    original = org_portal.require_active_organization_id
    path = "/v1/operator/organizations/tenant_a"

    def suspend_after_read(*args, **kwargs):
        original(*args, **kwargs)
        response = client.patch(path, headers=operator_headers, json={"status": "suspended"})
        assert response.status_code == 200, response.text

    monkeypatch.setattr(org_portal, "require_active_organization_id", suspend_after_read)
    result = sso_module.complete_login(jti=state.jti, code="x", tenant_id="tenant_a")
    claims = jwt.decode(result.access_token, options={"verify_signature": False})
    with SessionLocal() as db:
        member = db.get(MembershipModel, claims["membership_id"])
        assert member.user_id == result.user_id
        assert member.auth_version == claims["auth_version"]
    headers = {"Authorization": f"Bearer {result.access_token}", "x-aiw-org-slug": result.org_slug}
    assert client.get("/v1/auth/session", headers=headers).status_code == 401
    assert client.patch(path, headers=operator_headers, json={"status": "active"}).status_code == 200
    assert client.get("/v1/auth/session", headers=headers).status_code == 401


# ---------------------------------------------------------------------------
# API-level tests
# ---------------------------------------------------------------------------


def test_start_endpoint_redirects_to_idp(client, admin_headers) -> None:
    _set_sso_config(client, admin_headers)
    resp = client.get(
        "/v1/auth/sso/tenant_a/start",
        params={"next": "/dashboard"},
        follow_redirects=False,
    )
    assert resp.status_code in (302, 307)
    location = resp.headers.get("location") or resp.headers.get("Location")
    assert location and location.startswith(_IDP_AUTHORIZATION_ENDPOINT)


def test_start_endpoint_normalizes_unsafe_next_path(client, admin_headers) -> None:
    _set_sso_config(client, admin_headers)
    resp = client.get(
        "/v1/auth/sso/tenant_a/start",
        params={"next": "//evil.example/phish"},
        follow_redirects=False,
    )
    assert resp.status_code in (302, 307)
    location = resp.headers.get("location") or resp.headers.get("Location")
    assert location
    state_id = parse_qs(urlsplit(location).query)["state"][0]

    assert store.sso_state[state_id]["redirect_after_path"] == "/dashboard"


def test_start_and_callback_endpoints_use_discovery_metadata(
    client, admin_headers, monkeypatch
) -> None:
    _set_discovery_sso_config(client, admin_headers)
    private_key, jwk = _rsa_jwk_pair()
    monkeypatch.setattr(
        oidc_module,
        "fetch_openid_configuration",
        lambda discovery_url: _discovery_payload(),
    )
    monkeypatch.setattr(
        oidc_module,
        "fetch_jwks",
        lambda jwks_uri: {"keys": [jwk]},
    )

    start_resp = client.get(
        "/v1/auth/sso/tenant_a/start",
        params={"next": "/ops/release"},
        follow_redirects=False,
    )
    assert start_resp.status_code in (302, 307)
    location = start_resp.headers.get("location") or start_resp.headers.get("Location")
    assert location and location.startswith(_IDP_AUTHORIZATION_ENDPOINT)
    state_id = parse_qs(urlsplit(location).query)["state"][0]
    state = store.sso_state[state_id]

    def fake_exchange(**kwargs):
        assert kwargs["token_endpoint"] == _IDP_TOKEN_ENDPOINT
        return {
            "id_token": _rs_id_token(
                private_key=private_key,
                kid=str(jwk["kid"]),
                nonce=str(state["nonce"]),
            )
        }

    monkeypatch.setattr(oidc_module, "exchange_code_for_tokens", fake_exchange)

    callback_resp = client.get(
        "/v1/auth/sso/tenant_a/callback",
        params={"code": "auth-code", "state": state_id},
    )

    assert callback_resp.status_code == 200, callback_resp.text
    body = callback_resp.json()
    assert body["access_token"]
    assert body["organization_id"] == "tenant_a"
    assert body["redirect_after_path"] == "/ops/release"


def test_callback_endpoint_returns_org_slug_for_seeded_organization(
    client, monkeypatch
) -> None:
    ensure_organization("org_aiw-demo", slug="aiw-demo", name="AIW Demo")
    ensure_user("aiw_demo_admin", email="aiw_demo_admin@fixtures.test")
    ensure_membership(organization_id="org_aiw-demo", user_id="aiw_demo_admin", role="admin")
    admin_token = issue_access_token(
        role="admin",
        user_id="aiw_demo_admin",
        organization_id="org_aiw-demo",
        org_slug="aiw-demo",
    ).access_token
    _set_sso_config(client, {"Authorization": f"Bearer {admin_token}"})
    state = sso_module.start_login(tenant_id="org_aiw-demo")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {"id_token": _id_token(nonce=state.nonce)},
    )

    resp = client.get(
        "/v1/auth/sso/org_aiw-demo/callback",
        params={"code": "auth-code", "state": state.jti},
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["organization_id"] == "org_aiw-demo"
    assert body["org_slug"] == "aiw-demo"


def test_callback_endpoint_completes_handshake(
    client, admin_headers, monkeypatch
) -> None:
    _set_sso_config(client, admin_headers)
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(
        oidc_module,
        "exchange_code_for_tokens",
        lambda **kwargs: {"id_token": _id_token(nonce=state.nonce)},
    )
    resp = client.get(
        "/v1/auth/sso/tenant_a/callback",
        params={"code": "auth-code", "state": state.jti},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["access_token"]
    assert body["organization_id"] == "tenant_a"


def test_dev_portal_disabled_blocks_dev_login(monkeypatch, client) -> None:
    """When AIW_DEV_PORTAL_ENABLED=False, /v1/dev/* returns 404."""
    monkeypatch.setenv("AIW_DEV_PORTAL_ENABLED", "false")
    # Re-import settings to apply the env override.
    from app.core.config import get_settings
    get_settings.cache_clear()  # type: ignore[attr-defined]

    resp = client.post(
        "/v1/dev/bootstrap-org",
        json={
            "name": "X",
            "slug": "x",
            "admin_email": "a@x.com",
            "hiring_manager_email": "hm@x.com",
            "hiring_specialist_email": "hs@x.com",
        },
        headers={"Authorization": "Bearer aiw-bootstrap-dev"},
    )
    assert resp.status_code == 404
    # Restore.
    monkeypatch.setenv("AIW_DEV_PORTAL_ENABLED", "true")
    get_settings.cache_clear()  # type: ignore[attr-defined]
