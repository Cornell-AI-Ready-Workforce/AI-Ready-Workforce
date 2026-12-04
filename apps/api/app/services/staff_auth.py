from datetime import datetime, timezone
import hashlib
import secrets

from cryptography.exceptions import InvalidKey
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from fastapi import HTTPException
from sqlalchemy import select, text

from app.core import rate_limit
from app.core.principal_context import PrincipalContext, with_principal
from app.core.security import UserContext, issue_access_token
from app.db.session import SessionLocal
from app.models.identity import MembershipModel, StaffSetupTokenModel, UserModel
from app.schemas.org_portal import StaffAuthResponse, StaffSetupContext
from app.services import org_portal
from app.services.org_directory import build_current_user_session
from app.core.staff_identity import WS23_ROLES

DUMMY_PASSWORD_HASH = "$argon2id$v=19$m=65536,t=3,p=1$d3MyMy1kdW1teS1zYWx0ISE$x9tcbSgqzlhTNdv7/fS6vjNqt+Wo4pZ8uLalAETRpOQ"


def hash_password(password: str) -> str:
    # One lane, the same as DUMMY_PASSWORD_HASH, so a login for an unknown account
    # costs what a real one costs. More lanes also deadlock on cryptography 50
    # (OpenSSL 4.0) when request threads derive or verify concurrently on Linux;
    # 51.0.0 fixes the deadlock.
    return Argon2id(
        salt=secrets.token_bytes(16), length=32, iterations=3, lanes=1, memory_cost=65536
    ).derive_phc_encoded(password.encode("utf-8"))


def _principal(member):
    return PrincipalContext(
        tenant_id=member.organization_id, user_id=member.user_id, actor_type="staff", roles=(member.role,)
    )


def auth_response(db, member, org):
    issued = issue_access_token(
        role=member.role,
        user_id=member.user_id,
        organization_id=org.id,
        org_slug=org.slug,
        membership_id=member.id,
        auth_version=member.auth_version,
        auth_method="password",
    )
    session = build_current_user_session(
        user_id=member.user_id, organization_id=org.id, role=member.role, session_mode="password", db=db
    )
    return StaffAuthResponse(
        access_token=issued.access_token,
        token_type=issued.token_type,
        expires_at=issued.expires_at,
        kid=issued.kid,
        session=session,
    )


def throttle(request, *, bucket="staff_auth"):
    try:
        allowed, _ = rate_limit.get_rate_limit_store().hit(
            f"ratelimit:{bucket}:{rate_limit.client_ip(request)}", limit=20, window_seconds=60
        )
    except Exception:
        raise HTTPException(503, "Authentication rate limiter is unavailable") from None
    if not allowed:
        raise HTTPException(429, "Rate limit exceeded", headers={"Retry-After": "60"})


def sign_in(payload, slug, request):
    throttle(request)
    with SessionLocal() as db:
        org = org_portal.organization_by_slug(db, slug)
        if org.staff_auth_mode != "password":
            raise HTTPException(403, "Password authentication is unavailable")
        org_portal.require_active_organization(org, 403)
        email = org_portal.check_email_domain(org, payload.email)
        key = f"ratelimit:staff_failed:{org.id}:{hashlib.sha256(email.encode()).hexdigest()}"
        try:
            if rate_limit.get_rate_limit_store().count(key) >= 5:
                raise HTTPException(429, "Rate limit exceeded", headers={"Retry-After": "900"})
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503, "Authentication rate limiter is unavailable") from None
        row = db.execute(
            select(MembershipModel, UserModel)
            .join(UserModel, UserModel.id == MembershipModel.user_id)
            .where(
                MembershipModel.organization_id == org.id,
                UserModel.email == email,
                MembershipModel.role.in_(WS23_ROLES),
            )
        ).first()
        valid = False
        eligible = bool(row and row[0].password_hash and row[0].is_active and row[1].is_active)
        password_hash = row[0].password_hash if eligible else DUMMY_PASSWORD_HASH
        try:
            Argon2id.verify_phc_encoded(payload.password.get_secret_value().encode("utf-8"), password_hash)
            valid = eligible
        except InvalidKey, ValueError:
            pass
        if not valid:
            try:
                rate_limit.get_rate_limit_store().hit(key, limit=5, window_seconds=900)
            except Exception:
                raise HTTPException(503, "Authentication rate limiter is unavailable") from None
            raise HTTPException(401, "Invalid staff credentials")
        member_id, version, tenant_id = row[0].id, row[0].auth_version, org.id
        principal = _principal(row[0])
    with with_principal(principal), org_portal.shared_portal_session(tenant_id, write=True) as db:
        member = org_portal.member_in_org(db, tenant_id, member_id, lock=True)
        user = db.scalar(select(UserModel).where(UserModel.id == member.user_id).with_for_update())
        org = org_portal.registered_organization(db, tenant_id)
        if (
            not member.is_active
            or not user.is_active
            or member.auth_version != version
            or org.slug != slug
            or org.staff_auth_mode != "password"
        ):
            raise HTTPException(401, "Invalid staff credentials")
        org_portal.require_active_organization(org, 403)
        org_portal.active_config(db, tenant_id)
        member.last_signed_in_at = datetime.now(timezone.utc)
        result = auth_response(db, member, org)
    return result


def _validate_setup(db, token, slug):
    if token is None:
        raise HTTPException(404, "Setup link not found")
    org = org_portal.registered_organization(db, token.tenant_id)
    if org.slug != slug:
        raise HTTPException(404, "Setup link not found")
    member = org_portal.member_in_org(db, token.tenant_id, token.membership_id)
    user = db.get(UserModel, member.user_id)
    if (
        token.consumed_at
        or token.revoked_at
        or token.expires_at <= datetime.now(timezone.utc)
        or not member.is_active
        or user is None
        or not user.is_active
        or org.staff_auth_mode != "password"
    ):
        raise HTTPException(410, "Setup link is no longer valid")
    org_portal.require_active_organization(org, 403)
    return org, member, user


def inspect_setup(token_value, slug):
    digest = hashlib.sha256(token_value.encode()).hexdigest()
    with SessionLocal() as db:
        db.execute(text("SELECT set_config('app.staff_setup_digest', :digest, true)"), {"digest": digest})
        token = db.scalar(select(StaffSetupTokenModel).where(StaffSetupTokenModel.token_hash == digest))
        org, member, user = _validate_setup(db, token, slug)
        result = StaffSetupContext(
            organization=org_portal.public_organization(org), email=user.email, expires_at=token.expires_at
        ), (token.id, member.id, _principal(member))
    with with_principal(_principal(member)), org_portal.shared_portal_session(org.id) as config_db:
        org_portal.active_config(config_db, org.id)
    return result


def complete_setup(payload, slug, request):
    throttle(request, bucket="staff_setup")
    _, (token_id, member_id, principal) = inspect_setup(payload.token, slug)
    password_hash = hash_password(payload.password.get_secret_value())
    with with_principal(principal), org_portal.shared_portal_session(principal.tenant_id, write=True) as db:
        # Setup/reset/disable lock the membership before its setup tokens.
        member = org_portal.member_in_org(db, principal.tenant_id, member_id, lock=True)
        token = db.scalar(
            select(StaffSetupTokenModel)
            .where(StaffSetupTokenModel.tenant_id == principal.tenant_id, StaffSetupTokenModel.id == token_id)
            .with_for_update()
        )
        org, member, user = _validate_setup(db, token, slug)
        org_portal.active_config(db, org.id)
        now = datetime.now(timezone.utc)
        member.password_hash = password_hash
        member.password_set_at = now
        member.last_signed_in_at = now
        member.auth_version += 1
        token.consumed_at = now
        org_portal._audit(
            db,
            UserContext(role=member.role, user_id=member.user_id, organization_id=org.id, org_slug=org.slug),
            org.id,
            "staff_setup_complete",
            member.id,
        )
        result = auth_response(db, member, org)
    return result
