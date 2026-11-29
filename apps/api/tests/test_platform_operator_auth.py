from __future__ import annotations

from datetime import datetime, timedelta, timezone

import jwt
import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.core.principal_context import PlatformOperatorContext, with_principal
from app.core.security import ALLOWED_ROLES, STAFF_ROLES, issue_access_token
from app.db.router import TenantRoutingError, get_session_for_current_tenant


def _raw_operator_token(*, subject: str, **extra_claims: str) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": subject,
            "role": "platform_operator",
            "actor_type": "platform_operator",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(hours=1)).timestamp()),
            "iss": settings.jwt_issuer,
            "aud": settings.jwt_audience,
            **extra_claims,
        },
        settings.jwt_signing_keys[settings.jwt_active_kid],
        algorithm="HS256",
        headers={"kid": settings.jwt_active_kid},
    )


@pytest.mark.parametrize("domain", [None, " "])
def test_configured_operators_require_an_email_domain(monkeypatch, domain):
    monkeypatch.delenv("AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN", raising=False)
    values = {} if domain is None else {"platform_operator_email_domain": domain}
    with pytest.raises(ValueError, match="AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN"):
        Settings(platform_operator_emails={"operator@example.test"}, **values)


def test_operator_settings_accept_only_the_configured_domain():
    with pytest.raises(ValidationError, match="Every address"):
        Settings(platform_operator_email_domain="example.test", platform_operator_emails={"operator@sub.example.test"})
    settings = Settings(platform_operator_email_domain=" Example.TEST ", platform_operator_emails={" Operator@Example.TEST "})
    assert settings.platform_operator_emails == {"operator@example.test"}
    assert settings.platform_operator_email_domain == "example.test"


def test_operator_settings_refuse_a_domain_with_an_at_sign():
    with pytest.raises(ValidationError, match="AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN"):
        Settings(platform_operator_email_domain="@example.test", platform_operator_emails={"operator@example.test"})


def test_operator_settings_allow_an_empty_allowlist_without_a_domain(monkeypatch):
    monkeypatch.delenv("AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN", raising=False)
    settings = Settings(platform_operator_emails=set())
    assert settings.platform_operator_emails == set()
    assert settings.platform_operator_email_domain is None


def test_operator_settings_error_hides_the_address():
    email = "operator@sub.example.test"
    with pytest.raises(ValidationError, match="Every address") as error:
        Settings(platform_operator_email_domain="example.test", platform_operator_emails={email})
    assert email not in str(error.value)


def test_operator_login_checks_configured_domain_even_if_address_is_allowlisted(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "platform_operator_email_domain", "example.test", raising=False)
    monkeypatch.setattr(settings, "platform_operator_emails", {"operator@example.test", "operator@cornell.edu"})
    for email, expected in [("operator@example.test", 201), ("operator@cornell.edu", 401)]:
        response = client.post(
            "/v1/auth/operator-token", json={"email": email, "password": "operator-password-test"},
        )
        assert response.status_code == expected, response.text


def test_platform_operator_context_is_separate_and_has_no_tenant_claim() -> None:
    context = PlatformOperatorContext(subject="operator_1")

    assert context.actor_type == "platform_operator"
    assert context.subject == "operator_1"
    assert not hasattr(context, "tenant_id")
    assert not hasattr(context, "roles")


def test_operator_context_cannot_open_tenant_owned_session() -> None:
    with with_principal(PlatformOperatorContext(subject="operator_1")):
        with pytest.raises(
            TenantRoutingError,
            match="requires a tenant-bound principal",
        ):
            get_session_for_current_tenant()


def test_platform_operator_is_not_a_tenant_or_staff_role() -> None:
    assert "platform_operator" not in ALLOWED_ROLES
    assert "platform_operator" not in STAFF_ROLES


def test_operator_login_normalizes_allowlisted_cornell_email(client) -> None:
    response = client.post(
        "/v1/auth/operator-token",
        json={
            "email": "  Operator@Cornell.EDU ",
            "password": "operator-password-test",
        },
    )

    assert response.status_code == 201, response.text
    settings = get_settings()
    claims = jwt.decode(
        response.json()["access_token"],
        settings.jwt_signing_keys[settings.jwt_active_kid],
        algorithms=["HS256"],
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
    )
    assert claims["sub"] == "operator@cornell.edu"


@pytest.mark.parametrize(
    ("email", "password"),
    [
        ("not-allowlisted@cornell.edu", "operator-password-test"),
        ("operator@example.edu", "operator-password-test"),
        ("operator@cornell.edu", "wrong-password"),
    ],
)
def test_operator_login_rejects_invalid_credentials_generically(
    client,
    email: str,
    password: str,
) -> None:
    response = client.post(
        "/v1/auth/operator-token",
        json={"email": email, "password": password},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid operator credentials"


def test_operator_token_has_no_tenant_claims(client) -> None:
    response = client.post(
        "/v1/auth/operator-token",
        json={
            "email": "operator@cornell.edu",
            "password": "operator-password-test",
        },
    )
    assert response.status_code == 201, response.text

    settings = get_settings()
    claims = jwt.decode(
        response.json()["access_token"],
        settings.jwt_signing_keys[settings.jwt_active_kid],
        algorithms=["HS256"],
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
    )
    assert claims["sub"] == "operator@cornell.edu"
    assert claims["actor_type"] == "platform_operator"
    assert claims["role"] == "platform_operator"
    assert "tenant_id" not in claims
    assert "organization_id" not in claims
    assert "org_slug" not in claims


def test_operator_token_with_tenant_claim_is_rejected(client) -> None:
    token = _raw_operator_token(
        subject="operator@cornell.edu",
        tenant_id="tenant_a",
    )

    response = client.get(
        "/v1/analytics/score-completions",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401


def test_operator_token_with_organization_claim_is_rejected(client) -> None:
    token = _raw_operator_token(
        subject="operator@cornell.edu",
        organization_id="tenant_a",
    )

    response = client.get(
        "/v1/analytics/score-completions",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401


def test_operator_is_blocked_from_ordinary_staff_route(
    client,
    operator_headers,
) -> None:
    response = client.get("/v1/cases", headers=operator_headers)

    assert response.status_code == 403


def test_tenant_admin_is_blocked_from_operator_route(
    client,
    admin_headers,
) -> None:
    response = client.get("/v1/operator/session", headers=admin_headers)

    assert response.status_code == 403


def test_tenant_token_cannot_cross_into_operator_route(client, admin_headers) -> None:
    token = issue_access_token(
        role="admin",
        user_id="admin_1",
        tenant_id="tenant_a",
    ).access_token

    response = client.get(
        "/v1/analytics/ai-use-summary",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 403


def test_staff_token_contains_membership_revocation_claims(client, admin_headers) -> None:
    issued = issue_access_token(
        role="admin",
        user_id="admin_1",
        tenant_id="tenant_a",
        org_slug="tenant-a",
    )
    settings = get_settings()
    claims = jwt.decode(
        issued.access_token,
        settings.jwt_signing_keys[issued.kid],
        algorithms=["HS256"],
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
    )

    assert set(claims) == {
        "sub",
        "role",
        "organization_id",
        "tenant_id",
        "org_slug",
        "membership_id",
        "auth_version",
        "auth_method",
        "iat",
        "exp",
        "iss",
        "aud",
    }
    assert claims["organization_id"] == claims["tenant_id"] == "tenant_a"


def test_operator_session_route_uses_operator_context(
    client,
    operator_headers,
) -> None:
    response = client.get("/v1/operator/session", headers=operator_headers)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "subject": "operator@cornell.edu",
        "actor_type": "platform_operator",
    }


@pytest.mark.parametrize(("ttl", "status"), [(86_400, 201), (86_401, 422), (0, 422)])
def test_operator_login_lifetime_is_at_most_24_hours(client, ttl, status) -> None:
    response = client.post(
        "/v1/auth/operator-token",
        json={"email": "operator@cornell.edu", "password": "operator-password-test", "expires_in_seconds": ttl},
    )

    assert response.status_code == status, response.text
    if status == 201:
        claims = jwt.decode(response.json()["access_token"], options={"verify_signature": False})
        assert claims["exp"] - claims["iat"] == 86_400


def test_operator_login_refuses_a_default_lifetime_over_24_hours(client, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "jwt_default_ttl_seconds", 86_401)

    response = client.post(
        "/v1/auth/operator-token",
        json={"email": "operator@cornell.edu", "password": "operator-password-test"},
    )

    assert response.status_code == 500


@pytest.mark.parametrize(("lifetime", "drop", "status"), [
    (86_400, None, 200),
    (86_401, None, 401),
    (3_600, "iat", 401),
    (3_600, "exp", 401),
])
def test_operator_token_needs_iat_exp_and_a_24_hour_lifetime(client, lifetime, drop, status) -> None:
    # Tokens minted before the cap carry longer lifetimes; they stop working too.
    settings = get_settings()
    now = int(datetime.now(timezone.utc).timestamp())
    claims = {
        "sub": "operator@cornell.edu", "role": "platform_operator", "actor_type": "platform_operator",
        "iat": now, "exp": now + lifetime, "iss": settings.jwt_issuer, "aud": settings.jwt_audience,
    }
    claims.pop(drop, None)
    token = jwt.encode(claims, settings.jwt_signing_keys[settings.jwt_active_kid], algorithm="HS256",
                       headers={"kid": settings.jwt_active_kid})

    response = client.get("/v1/operator/session", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == status, response.text
