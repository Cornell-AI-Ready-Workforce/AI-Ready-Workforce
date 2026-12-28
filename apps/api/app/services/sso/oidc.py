"""OIDC Authorization-Code + PKCE handshake (Phase 2B.2).

A deliberately small OIDC client built on PyJWT (already a dep) and
``urllib`` so we don't pull in a heavy SSO library for what is, at this
phase, a single happy path. Two functions own the flow:

* :func:`start_login` — generates PKCE / state / nonce, persists the row
  in ``sso_state`` (TENANT_OWNED, RLS-protected on Postgres), returns
  the authorize URL the caller redirects the browser to.
* :func:`complete_login` — consumes the state once, exchanges the IdP
  authorization code for an ID token, fully verifies it (signature,
  issuer, audience, expiry, nonce binding), then auto-provisions the
  user + membership when ``sso_config.auto_provision`` is true and
  finally mints a AI-Ready Workforce session JWT.

Tenant config can either provide endpoints directly or opt into OpenID
Discovery via ``discovery_url`` / ``openid_configuration_url``. Discovery
metadata is trusted only when its ``issuer`` exactly matches the tenant
issuer.

The token-exchange round-trip is hoisted into a module-level
:func:`exchange_code_for_tokens` helper so tests can monkeypatch it
without a network mock framework.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import jwt
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import IntegrityError

from app.core.audit_hash import compute_audit_entry_hash
from app.core.security import (
    ALLOWED_ROLES,
    HIRING_SPECIALIST_ROLE,
    IssuedToken,
    issue_access_token,
)
from app.core.config import get_settings
from app.core.runtime_mode import is_production
from app.core.principal_context import PrincipalContext, with_principal
from app.services.org_directory import (
    get_active_membership,
)
from app.services.sso.client_secret import resolve_client_secret
from app.services.sso.errors import INACTIVE_MEMBER_ERROR, SSODisabledError, SSOError
from app.services.sso.provisioning import provision_membership, require_active_user
from app.repositories.organization_lookup import (
    slug_for_organization_id,
)
from app.db.session import SessionLocal
from app.models.events import (
    AuditLogModel,
)
from app.models.identity import (
    MembershipModel,
    SSOStateModel,
    UserIdentityModel,
    UserModel,
)
from app.models.organizations import (
    TenantConfigModel,
)


# ---------------------------------------------------------------------------
# Public dataclasses + errors
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SSOStartState:
    jti: str
    nonce: str
    code_verifier: str
    authorize_url: str
    expires_at: datetime


@dataclass(frozen=True)
class SSOLoginResult:
    user_id: str
    organization_id: str
    org_slug: str
    role: str
    email: str
    redirect_after_path: str
    access_token: str
    expires_at: datetime


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _b64url_no_pad(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _generate_pkce_pair() -> tuple[str, str]:
    """Return ``(code_verifier, code_challenge)`` per RFC 7636 S256."""
    verifier = _b64url_no_pad(secrets.token_bytes(32))
    challenge = _b64url_no_pad(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _set_sso_tenant_scope(db, tenant_id: str) -> None:
    bind = db.get_bind()
    if bind.dialect.name == "postgresql":
        db.execute(text("SELECT set_config('app.current_tenant_id', :v, true)"), {"v": tenant_id})


def _sso_config_for(tenant_id: str) -> dict[str, Any]:
    with SessionLocal() as db:
        _set_sso_tenant_scope(db, tenant_id)
        row = db.get(TenantConfigModel, tenant_id)
    sso = dict(row.sso_config or {}) if row is not None else {}
    if not sso:
        raise SSOError(f"tenant {tenant_id!r} has no SSO configuration")
    return sso


def _discovery_url_for(sso_config: dict[str, Any]) -> str | None:
    raw = sso_config.get("discovery_url") or sso_config.get("openid_configuration_url")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def fetch_openid_configuration(discovery_url: str) -> dict[str, Any]:  # pragma: no cover — wired in production only
    request = urllib.request.Request(
        discovery_url,
        headers={"Accept": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=10) as resp:
        if resp.status != 200:
            raise SSOError(f"IdP discovery endpoint returned {resp.status}")
        payload = json.loads(resp.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise SSOError("IdP discovery endpoint returned a non-object payload")
    return payload


def _resolved_sso_config_for(tenant_id: str) -> dict[str, Any]:
    sso = _sso_config_for(tenant_id)
    discovery_url = _discovery_url_for(sso)
    if discovery_url is None:
        return sso

    metadata = fetch_openid_configuration(discovery_url)
    discovered_issuer = metadata.get("issuer")
    configured_issuer = sso.get("issuer")
    if isinstance(configured_issuer, str) and configured_issuer.strip():
        if discovered_issuer != configured_issuer:
            raise SSOError("IdP discovery issuer does not match tenant SSO issuer")
    elif isinstance(discovered_issuer, str) and discovered_issuer.strip():
        sso["issuer"] = discovered_issuer
    else:
        raise SSOError("IdP discovery metadata is missing issuer")

    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        configured = sso.get(key)
        discovered = metadata.get(key)
        if (
            not (isinstance(configured, str) and configured.strip())
            and isinstance(discovered, str)
            and discovered.strip()
        ):
            sso[key] = discovered.strip()

    if "id_token_algorithms" not in sso:
        discovered_algorithms = metadata.get("id_token_signing_alg_values_supported")
        if isinstance(discovered_algorithms, list):
            algorithms = [str(item).strip() for item in discovered_algorithms if str(item).strip()]
            if algorithms:
                sso["id_token_algorithms"] = algorithms

    return sso


def _persist_state(
    *,
    jti: str,
    tenant_id: str,
    code_verifier: str,
    nonce: str,
    redirect_after_path: str,
    expires_at: datetime,
) -> None:
    now = _now()
    with SessionLocal() as db:
        _set_sso_tenant_scope(db, tenant_id)
        # Bound row growth (audit #9): only the callback marks consumed_at, so
        # abandoned/expired handshakes would otherwise accumulate forever. Each
        # start opportunistically drops this tenant's already-expired rows.
        db.execute(
            delete(SSOStateModel).where(
                SSOStateModel.tenant_id == tenant_id,
                SSOStateModel.expires_at <= now,
            )
        )
        db.add(
            SSOStateModel(
                jti=jti,
                tenant_id=tenant_id,
                code_verifier=code_verifier,
                nonce=nonce,
                redirect_after_path=redirect_after_path,
                expires_at=expires_at,
                consumed_at=None,
                created_at=now,
            )
        )
        db.commit()


def _state_payload(row: SSOStateModel) -> dict[str, Any]:
    return {
        "jti": row.jti,
        "tenant_id": row.tenant_id,
        "code_verifier": row.code_verifier,
        "nonce": row.nonce,
        "redirect_after_path": row.redirect_after_path,
        "expires_at": row.expires_at,
        "consumed_at": row.consumed_at,
        "created_at": row.created_at,
    }


def _user_id_for_email(email: str) -> str | None:
    # Emails are persisted normalized (org_directory._normalize_email lowercases
    # + strips on every write), and UserModel.email is unique+indexed, so an
    # exact-match query hits the index. The previous implementation materialized
    # and linear-scanned the entire global users table on every SSO login.
    normalized = email.strip().lower()
    with SessionLocal() as db:
        return db.execute(
            select(UserModel.id).where(UserModel.email == normalized)
        ).scalar_one_or_none()


def _user_id_for_provider_identity(provider_identity: str) -> str | None:
    with SessionLocal() as db:
        return db.execute(
            select(UserIdentityModel.user_id).where(
                UserIdentityModel.provider_identity == provider_identity
            )
        ).scalar_one_or_none()


_ACCOUNT_LINK_MAX_ATTEMPTS = 8
_INVITE_LINK_MEMBERSHIP_ERROR = (
    "id_token email belongs to an invite account that this organization has not "
    "invited; account linking is not permitted"
)


def _link_invite_identity(
    *,
    tenant_id: str,
    provider_identity: str,
    user_id: str,
    issuer: str,
) -> str:
    metadata = {
        "provider_identity": provider_identity,
        "issuer": issuer,
        "linked_user_id": user_id,
    }
    for _attempt in range(_ACCOUNT_LINK_MAX_ATTEMPTS):
        with SessionLocal() as db:
            _set_sso_tenant_scope(db, tenant_id)
            existing_identity = db.scalar(
                select(UserIdentityModel).where(
                    UserIdentityModel.provider_identity == provider_identity
                )
            )
            if existing_identity is not None:
                if existing_identity.user_id == user_id:
                    return user_id
                raise SSOError(
                    "SSO provider identity is already linked to a different user"
                )

            target_user = db.scalar(
                select(UserModel)
                .where(UserModel.id == user_id)
                .with_for_update()
            )
            if target_user is None:
                raise SSOError(
                    "id_token email belongs to an invite account whose user record is unavailable"
                )
            if target_user.is_active is not True:
                raise SSOError(
                    "id_token email belongs to an inactive invite account; account linking is not permitted"
                )
            active_membership = db.scalar(
                select(MembershipModel)
                .where(
                    MembershipModel.organization_id == tenant_id,
                    MembershipModel.user_id == user_id,
                    MembershipModel.is_active.is_(True),
                )
                .with_for_update()
            )
            if active_membership is None:
                raise SSOError(_INVITE_LINK_MEMBERSHIP_ERROR)

            now = _now()
            db.add(
                UserIdentityModel(
                    id=str(uuid4()),
                    user_id=user_id,
                    provider_identity=provider_identity,
                    created_at=now,
                )
            )
            try:
                db.flush()
            except IntegrityError:
                db.rollback()
            else:
                previous = db.scalar(
                    select(AuditLogModel)
                    .where(AuditLogModel.tenant_id == tenant_id)
                    .order_by(AuditLogModel.created_at.desc(), AuditLogModel.id.desc())
                    .limit(1)
                    .with_for_update()
                )
                previous_hash = (
                    previous.entry_hash if previous is not None else "GENESIS"
                )
                entry_id = str(uuid4())
                db.add(
                    AuditLogModel(
                        id=entry_id,
                        tenant_id=tenant_id,
                        actor_role="admin",
                        action="sso_account_link",
                        resource_type="user",
                        resource_id=user_id,
                        metadata_json=metadata,
                        prev_hash=previous_hash,
                        entry_hash=compute_audit_entry_hash(
                            prev_hash=previous_hash,
                            entry_id=entry_id,
                            tenant_id=tenant_id,
                            actor_role="admin",
                            action="sso_account_link",
                            resource_type="user",
                            resource_id=user_id,
                            metadata=metadata,
                            created_at=now,
                        ),
                        created_at=now,
                    )
                )
                try:
                    db.commit()
                except IntegrityError:
                    db.rollback()
                else:
                    return user_id

        race_owner_id = _user_id_for_provider_identity(provider_identity)
        if race_owner_id is None:
            continue
        if race_owner_id == user_id:
            return user_id
        raise SSOError(
            "SSO provider identity is already linked to a different user"
        )

    raise SSOError("SSO account linking could not be completed safely; retry")


# Token endpoint lookup — split out so tests can monkeypatch.
def exchange_code_for_tokens(
    *,
    token_endpoint: str,
    code: str,
    code_verifier: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
) -> dict[str, Any]:  # pragma: no cover — wired in production only
    body = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": code_verifier,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        token_endpoint,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as resp:
        if resp.status != 200:
            raise SSOError(f"IdP token endpoint returned {resp.status}")
        return json.loads(resp.read().decode("utf-8"))


def fetch_jwks(jwks_uri: str) -> dict[str, Any]:  # pragma: no cover — wired in production only
    request = urllib.request.Request(
        jwks_uri,
        headers={"Accept": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=10) as resp:
        if resp.status != 200:
            raise SSOError(f"IdP JWKS endpoint returned {resp.status}")
        payload = json.loads(resp.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise SSOError("IdP JWKS endpoint returned a non-object payload")
    return payload


def _configured_id_token_algorithms(
    sso_config: dict[str, Any],
    *,
    default: list[str],
) -> list[str]:
    raw = sso_config.get("id_token_algorithms")
    if raw is None:
        raw = sso_config.get("id_token_algorithm")
    if isinstance(raw, str):
        algorithms = [item.strip() for item in raw.split(",") if item.strip()]
    elif isinstance(raw, list):
        algorithms = [str(item).strip() for item in raw if str(item).strip()]
    else:
        algorithms = []
    return algorithms or default


def _resolve_hs_id_token_signing_key(sso_config: dict[str, Any], client_secret: str) -> str:
    """Return the symmetric key used to verify demo/shared-secret ID tokens."""
    secret = sso_config.get("id_token_signing_secret")
    if not isinstance(secret, str) or not secret:
        secret = client_secret
    if not isinstance(secret, str) or not secret:
        raise SSOError(
            "tenant SSO config has no id_token_signing_secret or client_secret"
        )
    return secret


def _resolve_jwks_id_token_key(
    *,
    sso_config: dict[str, Any],
    id_token: str,
    jwks_uri: str,
) -> tuple[Any, list[str]]:
    allowed_algorithms = _configured_id_token_algorithms(
        sso_config,
        default=["RS256"],
    )
    if any(algorithm.startswith("HS") for algorithm in allowed_algorithms):
        raise SSOError("JWKS ID-token verification requires asymmetric algorithms")

    try:
        header = jwt.get_unverified_header(id_token)
    except jwt.InvalidTokenError as exc:
        raise SSOError(f"invalid id_token header: {exc}") from exc

    token_alg = header.get("alg")
    if token_alg not in allowed_algorithms:
        raise SSOError(f"id_token alg {token_alg!r} is not allowed")
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise SSOError("id_token header is missing 'kid'")

    jwks = fetch_jwks(jwks_uri)
    keys = jwks.get("keys")
    if not isinstance(keys, list):
        raise SSOError("IdP JWKS payload is missing keys")
    matching_key = next((key for key in keys if isinstance(key, dict) and key.get("kid") == kid), None)
    if matching_key is None:
        raise SSOError("IdP JWKS has no key matching the id_token kid")
    jwk_alg = matching_key.get("alg")
    if isinstance(jwk_alg, str) and jwk_alg and jwk_alg not in allowed_algorithms:
        raise SSOError(f"JWKS key alg {jwk_alg!r} is not allowed")

    return jwt.PyJWK.from_dict(matching_key).key, allowed_algorithms


def _resolve_id_token_verification_key(
    *,
    sso_config: dict[str, Any],
    client_secret: str,
    id_token: str,
) -> tuple[Any, list[str]]:
    jwks_uri = sso_config.get("jwks_uri")
    if isinstance(jwks_uri, str) and jwks_uri.strip():
        return _resolve_jwks_id_token_key(
            sso_config=sso_config,
            id_token=id_token,
            jwks_uri=jwks_uri.strip(),
        )
    # HS256 verifies the id_token with the client_secret as a shared symmetric
    # key — fine for local/dev IdPs, but in production it is a key-management /
    # algorithm-confusion risk. A real IdP publishes asymmetric keys via
    # jwks_uri; production must refuse the shared-secret fallback rather than
    # silently accept it (rule 6 — fail loud, no hidden default).
    if is_production(get_settings().runtime_env):
        raise SSOError(
            "tenant SSO config has no jwks_uri; HS256 shared-secret id_token "
            "verification is not permitted in production — configure an "
            "asymmetric IdP (jwks_uri)"
        )
    key = _resolve_hs_id_token_signing_key(sso_config, client_secret)
    return key, _configured_id_token_algorithms(
        sso_config,
        default=["HS256"],
    )


# ---------------------------------------------------------------------------
# /start
# ---------------------------------------------------------------------------


def require_sso_enabled() -> None:
    if not get_settings().sso_enabled:
        raise SSODisabledError("single sign-on is not enabled for this deployment")


def _normalize_redirect_after_path(value: str) -> str:
    path = value.strip()
    if not path.startswith("/") or path.startswith("//"):
        return "/dashboard"
    return path


def start_login(
    *,
    tenant_id: str,
    redirect_after_path: str = "/dashboard",
    ttl_seconds: int = 600,
) -> SSOStartState:
    require_sso_enabled()
    sso = _resolved_sso_config_for(tenant_id)
    auth_endpoint = sso.get("authorization_endpoint")
    client_id = sso.get("client_id")
    redirect_uri = sso.get("redirect_uri")
    if not (
        isinstance(auth_endpoint, str)
        and isinstance(client_id, str)
        and isinstance(redirect_uri, str)
    ):
        raise SSOError(
            "tenant SSO config is missing authorization_endpoint, "
            "client_id, or redirect_uri"
        )

    verifier, challenge = _generate_pkce_pair()
    nonce = _b64url_no_pad(secrets.token_bytes(16))
    jti = _b64url_no_pad(secrets.token_bytes(24))
    expires_at = _now() + timedelta(seconds=ttl_seconds)

    _persist_state(
        jti=jti,
        tenant_id=tenant_id,
        code_verifier=verifier,
        nonce=nonce,
        redirect_after_path=_normalize_redirect_after_path(redirect_after_path),
        expires_at=expires_at,
    )

    params = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "scope": sso.get("scope", "openid email profile"),
            "state": jti,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    authorize_url = f"{auth_endpoint}?{params}"

    return SSOStartState(
        jti=jti,
        nonce=nonce,
        code_verifier=verifier,
        authorize_url=authorize_url,
        expires_at=expires_at,
    )


# ---------------------------------------------------------------------------
# /callback
# ---------------------------------------------------------------------------


def _consume_state(jti: str, expected_tenant_id: str) -> dict[str, Any]:
    with SessionLocal() as db:
        _set_sso_tenant_scope(db, expected_tenant_id)
        now = _now()
        # One conditional update: two concurrent callbacks cannot both consume.
        state_row = db.scalar(
            update(SSOStateModel)
            .where(
                SSOStateModel.jti == jti,
                SSOStateModel.tenant_id == expected_tenant_id,
                SSOStateModel.consumed_at.is_(None),
                SSOStateModel.expires_at > now,
            )
            .values(consumed_at=now)
            .returning(SSOStateModel)
        )
        if state_row is None:
            refused = db.get(SSOStateModel, jti)
            raise SSOError(
                "unknown SSO state" if refused is None
                else "SSO state does not belong to this tenant" if refused.tenant_id != expected_tenant_id
                else "SSO state has already been used" if refused.consumed_at is not None
                else "SSO state has expired"
            )
        row = _state_payload(state_row)
        db.commit()
        return row

def complete_login(*, jti: str, code: str, tenant_id: str) -> SSOLoginResult:
    require_sso_enabled()
    sso = _resolved_sso_config_for(tenant_id)

    token_endpoint = sso.get("token_endpoint")
    client_id = sso.get("client_id")
    redirect_uri = sso.get("redirect_uri")
    issuer = sso.get("issuer")
    if not all(
        isinstance(v, str) and v
        for v in (token_endpoint, client_id, redirect_uri, issuer)
    ):
        raise SSOError(
            "tenant SSO config is missing token_endpoint, client_id, "
            "redirect_uri, or issuer"
        )

    state_row = _consume_state(jti, expected_tenant_id=tenant_id)
    # After the state check, so that a request without a valid login cannot start a secret read.
    client_secret = resolve_client_secret(sso, tenant_id)

    tokens = exchange_code_for_tokens(
        token_endpoint=token_endpoint,
        code=code,
        code_verifier=state_row["code_verifier"],
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
    )
    id_token = tokens.get("id_token")
    if not isinstance(id_token, str) or not id_token:
        raise SSOError("IdP did not return an id_token")

    signing_key, algorithms = _resolve_id_token_verification_key(
        sso_config=sso,
        client_secret=client_secret,
        id_token=id_token,
    )
    try:
        claims = jwt.decode(
            id_token,
            signing_key,
            algorithms=algorithms,
            audience=client_id,
            issuer=issuer,
        )
    except jwt.InvalidTokenError as exc:
        raise SSOError(f"invalid id_token: {exc}") from exc

    if claims.get("nonce") != state_row["nonce"]:
        raise SSOError("id_token nonce does not match the SSO state")

    sub = claims.get("sub")
    email = claims.get("email")
    name = claims.get("name") or claims.get("preferred_username") or email
    if not isinstance(sub, str) or not sub:
        raise SSOError("id_token is missing 'sub'")
    if not isinstance(email, str) or "@" not in email:
        raise SSOError("id_token is missing a valid 'email'")

    auto_provision = bool(sso.get("auto_provision", False))
    default_role = sso.get("default_role") or HIRING_SPECIALIST_ROLE
    if default_role not in ALLOWED_ROLES:
        raise SSOError(f"sso default_role {default_role!r} is not allowed")

    from app.services.org_portal import require_active_organization_id

    # A suspended or archived organization refuses SSO before identity
    # linking, just-in-time provisioning, and token issuance (403).
    require_active_organization_id(tenant_id)

    provider_identity = f"sso:{issuer}:{sub}"
    canonical_user_id = _user_id_for_provider_identity(provider_identity)
    provisioning_principal = PrincipalContext(
        tenant_id=tenant_id,
        user_id="sso-provisioner",
        actor_type="staff",
        roles=("admin",),
    )
    with with_principal(provisioning_principal):
        if canonical_user_id is None:
            email_owner_id = _user_id_for_email(email)
            if email_owner_id is None or email_owner_id == provider_identity:
                canonical_user_id = provider_identity
            elif email_owner_id.startswith("invite:"):
                if (
                    "email_verified" in claims
                    and claims["email_verified"] is not True
                ):
                    raise SSOError(
                        "id_token has an unverified email; invite account linking is not permitted"
                    )
                if get_active_membership(tenant_id, email_owner_id) is None:
                    raise SSOError(_INVITE_LINK_MEMBERSHIP_ERROR)
                canonical_user_id = _link_invite_identity(
                    tenant_id=tenant_id,
                    provider_identity=provider_identity,
                    user_id=email_owner_id,
                    issuer=issuer,
                )
            else:
                raise SSOError(
                    "id_token email already belongs to a different user; "
                    "disable auto-provision or resolve account linking before retrying"
                )

        require_active_user(canonical_user_id)
        existing_membership = get_active_membership(
            tenant_id,
            canonical_user_id,
        )
        if existing_membership is None:
            if not auto_provision:
                raise SSOError(
                    "user is not a member of this tenant and auto-provision is disabled"
                )
            existing_membership = provision_membership(
                organization_id=tenant_id,
                user_id=canonical_user_id,
                email=email,
                display_name=str(name),
                role=default_role,
                issuer=issuer,
            )
            if existing_membership is None:
                raise SSOError(INACTIVE_MEMBER_ERROR)
        role = str(existing_membership["role"])

    org_slug = slug_for_organization_id(tenant_id)
    issued: IssuedToken = issue_access_token(
        role=role,
        user_id=canonical_user_id,
        tenant_id=tenant_id,
        org_slug=org_slug,
    )
    return SSOLoginResult(
        user_id=canonical_user_id,
        organization_id=tenant_id,
        org_slug=org_slug,
        role=role,
        email=email,
        redirect_after_path=state_row.get("redirect_after_path", "/dashboard"),
        access_token=issued.access_token,
        expires_at=issued.expires_at,
    )
