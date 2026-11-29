from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from threading import Lock

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import get_settings
from app.core.principal_context import PlatformOperatorContext
from app.core.request_context import get_request_id
from app.repositories.organization_lookup import slug_for_organization_id
from app.schemas.identity import PLATFORM_OPERATOR_TOKEN_MAX_TTL_SECONDS

logger = logging.getLogger("aiw.security")

ADMIN_ROLE = "admin"
HIRING_MANAGER_ROLE = "hiring_manager"
HIRING_SPECIALIST_ROLE = "hiring_specialist"
DEVELOPER_ROLE = "developer"
CANDIDATE_ROLE = "candidate"
PLATFORM_OPERATOR_ROLE = "platform_operator"

ALLOWED_ROLES = {
    ADMIN_ROLE,
    HIRING_MANAGER_ROLE,
    HIRING_SPECIALIST_ROLE,
    DEVELOPER_ROLE,
    CANDIDATE_ROLE,
    "org_admin",
    "org_staff",
}
STAFF_ROLES = (ADMIN_ROLE, HIRING_MANAGER_ROLE, HIRING_SPECIALIST_ROLE, DEVELOPER_ROLE)
HIRING_ROLES = (ADMIN_ROLE, HIRING_MANAGER_ROLE, HIRING_SPECIALIST_ROLE)
bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class UserContext:
    role: str
    user_id: str
    organization_id: str
    org_slug: str

    @property
    def tenant_id(self) -> str:
        return self.organization_id


@dataclass(frozen=True)
class IssuedToken:
    access_token: str
    token_type: str
    expires_at: datetime
    kid: str


class AuthenticationUnavailable(RuntimeError):
    """A stateful authentication backend failed closed."""


class OperatorApiKeyUnavailable(AuthenticationUnavailable):
    """An operator API key could not be verified or its use could not be recorded."""


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _extract_bearer_token(token: str | None) -> str:
    if token is None:
        raise _unauthorized("Missing bearer token")
    token = token.strip()
    if not token:
        raise _unauthorized("Invalid bearer token format")
    return token


def issue_access_token(
    *,
    role: str,
    user_id: str,
    organization_id: str | None = None,
    tenant_id: str | None = None,
    org_slug: str | None = None,
    expires_in_seconds: int | None = None,
    kid: str | None = None,
    membership_id: str | None = None,
    auth_version: int | None = None,
    auth_method: str = "sso",
) -> IssuedToken:
    if role not in ALLOWED_ROLES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown role")

    settings = get_settings()
    resolved_kid = kid or settings.jwt_active_kid
    signing_key = settings.jwt_signing_keys.get(resolved_kid)
    if signing_key is None:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Signing key not configured")

    now = datetime.now(timezone.utc)
    ttl_seconds = expires_in_seconds or settings.jwt_default_ttl_seconds
    expires_at = now + timedelta(seconds=ttl_seconds)
    resolved_organization_id = organization_id or tenant_id
    if not isinstance(resolved_organization_id, str) or not resolved_organization_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="organization_id is required")
    resolved_org_slug = org_slug or slug_for_organization_id(resolved_organization_id)

    payload = {
        "sub": user_id,
        "role": role,
        "organization_id": resolved_organization_id,
        "tenant_id": resolved_organization_id,
        "org_slug": resolved_org_slug,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
    }
    if role != CANDIDATE_ROLE:
        if membership_id is None:
            from sqlalchemy import select
            from app.db.session import SessionLocal
            from app.models.identity import MembershipModel
            with SessionLocal() as db:
                member = db.scalar(select(MembershipModel).where(
                    MembershipModel.user_id == user_id,
                    MembershipModel.organization_id == resolved_organization_id,
                    MembershipModel.role == role, MembershipModel.is_active.is_(True),
                ).order_by(MembershipModel.id))
                if member is not None:
                    membership_id, auth_version = member.id, member.auth_version
        if membership_id is None:
            raise HTTPException(409, "Provision an active staff membership before issuing a token")
        payload.update(membership_id=membership_id, auth_version=auth_version, auth_method=auth_method)
    token = jwt.encode(payload, signing_key, algorithm="HS256", headers={"kid": resolved_kid})
    return IssuedToken(access_token=token, token_type="bearer", expires_at=expires_at, kid=resolved_kid)


def issue_platform_operator_token(
    *,
    subject: str,
    expires_in_seconds: int | None = None,
    kid: str | None = None,
) -> IssuedToken:
    settings = get_settings()
    if subject not in settings.platform_operator_emails:
        from app.db.platform_operator_audit import (
            append_platform_operator_audit,
        )

        append_platform_operator_audit(
            actor_subject=subject,
            action="operator_token_mint",
            outcome="denied",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden",
        )

    resolved_kid = kid or settings.jwt_active_kid
    signing_key = settings.jwt_signing_keys.get(resolved_kid)
    if signing_key is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Signing key not configured",
        )

    ttl_seconds = settings.jwt_default_ttl_seconds if expires_in_seconds is None else expires_in_seconds
    if not 1 <= ttl_seconds <= PLATFORM_OPERATOR_TOKEN_MAX_TTL_SECONDS:
        # Only a misconfigured default reaches this: the request schema caps an explicit value.
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Operator token lifetime must be 1 to {PLATFORM_OPERATOR_TOKEN_MAX_TTL_SECONDS} seconds",
        )
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(seconds=ttl_seconds)
    payload = {
        "sub": subject,
        "role": PLATFORM_OPERATOR_ROLE,
        "actor_type": "platform_operator",
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
    }
    token = jwt.encode(
        payload,
        signing_key,
        algorithm="HS256",
        headers={"kid": resolved_kid},
    )

    from app.db.platform_operator_audit import (
        append_platform_operator_audit,
    )

    append_platform_operator_audit(
        actor_subject=subject,
        action="operator_token_mint",
        outcome="success",
    )
    return IssuedToken(
        access_token=token,
        token_type="bearer",
        expires_at=expires_at,
        kid=resolved_kid,
    )


def _operator_context_from_claims(
    claims: dict,
) -> PlatformOperatorContext | None:
    role = claims.get("role")
    actor_type = claims.get("actor_type")
    operator_claimed = (
        role == PLATFORM_OPERATOR_ROLE or actor_type == "platform_operator"
    )
    if not operator_claimed:
        return None
    if role != PLATFORM_OPERATOR_ROLE or actor_type != "platform_operator":
        return None
    if any(
        claim in claims
        for claim in ("organization_id", "tenant_id", "org_slug")
    ):
        return None
    issued_at, expires_at = claims.get("iat"), claims.get("exp")
    if not isinstance(issued_at, int) or not isinstance(expires_at, int):
        return None
    # Tokens minted before the cap lose access too, not only new mints.
    if not 0 < expires_at - issued_at <= PLATFORM_OPERATOR_TOKEN_MAX_TTL_SECONDS:
        return None
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject:
        return None
    if subject not in get_settings().platform_operator_emails:
        return None
    return PlatformOperatorContext(subject=subject)


def _claims_operator_marker_present(claims: dict) -> bool:
    return (
        claims.get("role") == PLATFORM_OPERATOR_ROLE
        or claims.get("actor_type") == "platform_operator"
    )


def _parse_bearer_token(
    authorization: str | None,
) -> UserContext | PlatformOperatorContext | None:
    """Parse and validate a Bearer token without raising; returns None on any failure."""
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    raw_token = authorization[len("bearer "):].strip()
    if not raw_token:
        return None

    from app.core.staff_identity import (
        SYNTHETIC_STAFF_TOKEN_PREFIX,
        resolve_synthetic_staff_token,
    )

    if raw_token.startswith(SYNTHETIC_STAFF_TOKEN_PREFIX):
        return resolve_synthetic_staff_token(raw_token)

    from app.core.operator_api_keys import (
        OPERATOR_API_KEY_PREFIX,
        authenticate_operator_api_key,
    )

    if raw_token.startswith(OPERATOR_API_KEY_PREFIX):
        return authenticate_operator_api_key(raw_token)

    settings = get_settings()
    try:
        headers = jwt.get_unverified_header(raw_token)
    except jwt.InvalidTokenError:
        return None

    kid = headers.get("kid")
    if not isinstance(kid, str) or not kid:
        return None

    signing_key = settings.jwt_signing_keys.get(kid)
    if signing_key is None:
        return None

    try:
        claims = jwt.decode(
            raw_token,
            signing_key,
            algorithms=["HS256"],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
        )
    except jwt.InvalidTokenError:
        return None

    operator = _operator_context_from_claims(claims)
    if operator is not None:
        return operator
    if _claims_operator_marker_present(claims):
        return None

    role = claims.get("role")
    user_id = claims.get("sub")
    organization_id = claims.get("organization_id") or claims.get("tenant_id")
    org_slug = claims.get("org_slug")

    if role not in ALLOWED_ROLES:
        return None
    if not isinstance(user_id, str) or not user_id:
        return None
    if not isinstance(organization_id, str) or not organization_id:
        return None
    if not isinstance(org_slug, str) or not org_slug:
        org_slug = slug_for_organization_id(organization_id)

    if role != CANDIDATE_ROLE:
        from app.core.staff_identity import resolve_staff_claims
        return resolve_staff_claims(claims)
    return UserContext(role=role, user_id=user_id, organization_id=organization_id, org_slug=org_slug)


def _request_principal(
    request: Request, token: str | None,
) -> UserContext | PlatformOperatorContext | None:
    """Authenticate once per request; the auth middleware normally stored the result.

    Storing the result on ``request.state`` keeps an operator API key use to
    one audit row per request.
    """
    unavailable = getattr(request.state, "authentication_unavailable", None)
    if unavailable:
        raise HTTPException(503, unavailable)
    if not hasattr(request.state, "user"):
        try:
            request.state.user = _parse_bearer_token(f"Bearer {_extract_bearer_token(token)}")
        except AuthenticationUnavailable as exc:
            raise HTTPException(503, str(exc)) from None
    return request.state.user


def get_user_context(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> UserContext:
    verified = _request_principal(request, credentials.credentials if credentials else None)
    if isinstance(verified, PlatformOperatorContext):
        raise HTTPException(403, "Forbidden")
    if not isinstance(verified, UserContext):
        raise _unauthorized("Invalid bearer token")
    requested_slug = request.headers.get("x-aiw-org-slug")
    if requested_slug and requested_slug.strip() != verified.org_slug:
        _record_slug_mismatch(verified, requested_slug.strip(), request)
        raise HTTPException(403, "Organization host mismatch")
    from app.core.portal_access import enforce_api_feature
    enforce_api_feature(verified, request.url.path)
    return verified


def get_platform_operator_context(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> PlatformOperatorContext:
    token = _extract_bearer_token(
        credentials.credentials if credentials is not None else None
    )
    verified = _request_principal(request, token)
    if isinstance(verified, PlatformOperatorContext):
        return verified
    if isinstance(verified, UserContext):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden",
        )
    raise _unauthorized("Invalid bearer token")


_SLUG_MISMATCH_DEDUP_WINDOW_SECONDS: float = 60.0
_SLUG_MISMATCH_DEDUP_CACHE_MAX_ENTRIES: int = 1024
_slug_mismatch_dedup: dict[tuple[str, str, str, str], float] = {}
_slug_mismatch_dedup_lock = Lock()


def _should_record_slug_mismatch(
    actor_id: str, verified_tenant_id: str, requested_slug: str, request_path: str
) -> bool:
    """Suppress repeated tenant_slug_mismatch audits within a short window.

    Dedup is per-process and best-effort — multiple worker processes may each
    emit one entry for the same spam burst, which is acceptable. The goal is
    bounding audit-log volume, not perfect deduplication.
    """
    key = (actor_id, verified_tenant_id, requested_slug, request_path)
    now = time.monotonic()
    with _slug_mismatch_dedup_lock:
        last = _slug_mismatch_dedup.get(key)
        if last is not None and now - last < _SLUG_MISMATCH_DEDUP_WINDOW_SECONDS:
            return False
        _slug_mismatch_dedup[key] = now
        if len(_slug_mismatch_dedup) > _SLUG_MISMATCH_DEDUP_CACHE_MAX_ENTRIES:
            cutoff = now - _SLUG_MISMATCH_DEDUP_WINDOW_SECONDS
            stale = [k for k, ts in _slug_mismatch_dedup.items() if ts < cutoff]
            for k in stale:
                _slug_mismatch_dedup.pop(k, None)
    return True


def _record_slug_mismatch(user: UserContext, requested_slug: str, request: Request) -> None:
    """Emit a tenant_slug_mismatch audit entry on the JWT-verified tenant's chain.

    Tenant source-of-truth rule: the host/slug header drives routing only; the
    JWT determines authorization. A header that disagrees with the verified
    tenant is recorded for audit so operators can detect spoofing attempts.
    """
    from app.repositories.audit import audit

    request_path = request.url.path
    if not _should_record_slug_mismatch(
        actor_id=user.user_id,
        verified_tenant_id=user.organization_id,
        requested_slug=requested_slug,
        request_path=request_path,
    ):
        return

    metadata = {
        "verified_tenant_id": user.organization_id,
        "verified_org_slug": user.org_slug,
        "requested_slug": requested_slug,
        "request_path": request_path,
        "actor_id": user.user_id,
        "source_type": "staff_session",
    }
    try:
        audit(
            user,
            action="tenant_slug_mismatch",
            resource_type="auth",
            resource_id=user.org_slug,
            metadata=metadata,
        )
    except Exception as error:
        # Audit emission must never mask the 403 — the security boundary is the raise above.
        logger.error(
            "tenant_slug_mismatch_audit_failed",
            extra={
                "request_id": get_request_id(),
                "verified_tenant_id": user.organization_id,
                "actor_id": user.user_id,
                "requested_slug": requested_slug,
                "request_path": request_path,
                "error_type": type(error).__name__,
            },
        )
