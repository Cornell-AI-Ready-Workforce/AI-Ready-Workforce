from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import hashlib
import re
import secrets
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, update, text
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.principal_context import PlatformOperatorContext, PrincipalContext, with_principal
from app.db.router import get_session_for_current_tenant
from app.db.session import SessionLocal
from app.models.assessments import (
    AssessmentRunModel,
)
from app.models.identity import (
    MembershipModel,
    StaffSetupTokenModel,
    UserModel,
)
from app.models.organizations import (
    OrganizationModel,
    TenantConfigModel,
    TenantPublicProfileModel,
)
from app.schemas.org_portal import (
    OrgEntryConfig,
    OrgCreateResponse,
    OrgPublicResponse,
    OrgStaffCreateResponse,
    OrgStaffListResponse,
    OrgStaffMember,
    OrgUpdateResponse,
    RESERVED_SLUGS,
    StaffSetupLinkResponse,
)
from app.db.platform_operator_audit import append_operator_audit_in_session, append_platform_operator_audit
from app.repositories.store import store
from app.core.staff_identity import WS23_ROLES
from app.core.portal_access import organization_config
from app.db.tenant_config import require_shared_tier




def public_organization(org):
    return OrgPublicResponse(
        slug=org.slug, name=org.name, allowed_email_domain=org.allowed_email_domain, staff_auth_mode=org.staff_auth_mode
    )


def registered_organization(db, organization_id):
    org = db.get(OrganizationModel, organization_id)
    if org is None:
        raise HTTPException(404, "Organization not found")
    return org


def organization_by_slug(db, slug):
    org = (
        db.scalar(select(OrganizationModel).where(OrganizationModel.slug == slug))
        if slug and slug not in RESERVED_SLUGS
        else None
    )
    if org is None or org.is_scenario_library:
        raise HTTPException(404, "Organization not found")
    return org


def require_active_organization(org, status_code):
    # Suspended and archived organizations refuse staff sign-in (403) and new
    # employee-link starts (409); candidates who already started continue.
    if org.status != "active":
        raise inactive_organization_error(org.status, status_code)


def inactive_organization_error(status, status_code):
    return HTTPException(status_code, {"error_code": f"organization_{status}", "detail": f"Organization is {status}"})


def require_active_organization_id(organization_id, status_code=403):
    """Read the authoritative status before any sign-in path links, provisions, or mints."""
    with SessionLocal() as db:
        require_active_organization(registered_organization(db, organization_id), status_code)


_STATUS_ACTIONS = {"active": "organization_activate", "suspended": "organization_suspend", "archived": "organization_archive"}


def update_organization(operator, organization_id, payload):
    try:
        with operator_target(operator, organization_id), SessionLocal.begin() as db:
            org = db.scalar(select(OrganizationModel).where(OrganizationModel.id == organization_id).with_for_update())
            if org.is_scenario_library:
                raise HTTPException(404, "Organization not found")
            now = datetime.now(timezone.utc)
            actions = []
            if payload.name is not None and payload.name != org.name:
                # The candidate-facing display name follows the org name unless branding overrides it.
                profile = db.get(TenantPublicProfileModel, organization_id)
                if profile is not None and profile.display_name == org.name:
                    profile.display_name, profile.updated_at = payload.name, now
                org.name = payload.name
                actions.append("organization_rename")
            if payload.allowed_email_domain is not None and payload.allowed_email_domain != org.allowed_email_domain:
                org.allowed_email_domain = payload.allowed_email_domain
                actions.append("organization_email_domain_change")
            if payload.status is not None and payload.status != org.status:
                db.execute(
                    update(MembershipModel)
                    .where(MembershipModel.organization_id == organization_id)
                    .values(auth_version=MembershipModel.auth_version + 1)
                )
                org.status = payload.status
                actions.append(_STATUS_ACTIONS[payload.status])
            if actions:
                org.updated_at = now
            for action in actions:
                append_operator_audit_in_session(
                    db, actor_subject=operator.subject, action=action, outcome="success", target_tenant_id=organization_id
                )
            return OrgUpdateResponse(**public_organization(org).model_dump(), organization_id=org.id, status=org.status)
    except HTTPException:
        append_platform_operator_audit(actor_subject=operator.subject, action="organization_update",
                                       outcome="denied", target_tenant_id=organization_id)
        raise


def org_entry_target(org_slug, kind):
    # Resolve only the public directory before installing a tenant principal.
    with SessionLocal() as db:
        org = organization_by_slug(db, org_slug)
        run_id = getattr(org, f"{kind}_entry_run_id")
        tenant_id = org.id
    with with_principal(PrincipalContext(
        tenant_id=tenant_id, user_id=f"{kind}_entry", actor_type="candidate_launch",
        roles=("candidate",), shared_tier_only=True,
    )), shared_portal_session(tenant_id) as db:
        if run_id is None:
            raise HTTPException(503, f"{kind} entry is not configured for organization {org_slug}")
        run = db.get(AssessmentRunModel, run_id)
        if run is None or run.organization_id != tenant_id:
            raise HTTPException(404, "assessment run not found")
    return tenant_id, run_id


def operator_org_entry(operator, organization_id, payload=None):
    action = "organization_entry_read" if payload is None else "organization_entry_replace"
    try:
        with operator_target(operator, organization_id), shared_portal_session(organization_id, write=payload is not None) as db:
            org = registered_organization(db, organization_id)
            if payload is not None:
                for run_id in (payload.study_entry_run_id, payload.open_entry_run_id):
                    if run_id is not None:
                        run = db.get(AssessmentRunModel, str(run_id))
                        if run is None or run.organization_id != org.id:
                            raise HTTPException(422, "Entry run must exist in this organization")
                for key, value in payload.model_dump(mode="json").items():
                    setattr(org, key, value)
                org.updated_at = datetime.now(timezone.utc)
            result = OrgEntryConfig.model_validate(org)
            append_operator_audit_in_session(db, actor_subject=operator.subject, action=action,
                                            outcome="success", target_tenant_id=organization_id)
            return result
    except HTTPException:
        append_platform_operator_audit(actor_subject=operator.subject, action=action,
                                       outcome="denied", target_tenant_id=organization_id)
        raise


def active_config(db, organization_id):
    config = organization_config(db, organization_id)
    if config.status != "active":
        raise HTTPException(503, "Organization configuration is unavailable")
    return config


@contextmanager
def shared_portal_session(organization_id, *, write=False):
    # Shared-only operations use the registry's database. Keep the tier lock
    # and mutations on this connection; non-shared tenants never reach the body.
    with SessionLocal.begin() as db:
        require_shared_tier(db, organization_id, write=write)
        yield db


def require_feature(db, organization_id, feature):
    if feature not in active_config(db, organization_id).portal_features:
        raise HTTPException(404, "Not Found")


def check_email_domain(org, email):
    normalized = email.strip().lower()
    if (
        normalized.count("@") != 1
        or any(c.isspace() for c in normalized)
        or normalized.rsplit("@", 1)[1] != org.allowed_email_domain
    ):
        raise HTTPException(422, {
            "error_code": "email_domain_mismatch",
            "detail": "Email must use the organization's allowed domain",
        })
    return normalized


@contextmanager
def operator_target(operator: PlatformOperatorContext, organization_id: str):
    # The registry is resolved before delegation; neither a header nor an org ID
    # alone grants access. OperatorContext was verified by the dependency.
    with SessionLocal() as db:
        registered_organization(db, organization_id)
    with with_principal(PrincipalContext(tenant_id=organization_id, user_id=operator.subject, actor_type="operator")):
        yield


@contextmanager
def portal_view_session(operator, organization_id, feature):
    action = f"portal_view_{'staff' if feature == 'team' else feature}_read"
    try:
        with operator_target(operator, organization_id), get_session_for_current_tenant() as db:
            db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            db.execute(text("SET TRANSACTION READ ONLY"))
            require_feature(db, organization_id, feature)
            yield db
    except Exception as exc:
        append_platform_operator_audit(
            actor_subject=operator.subject, action=action,
            outcome="denied" if isinstance(exc, HTTPException) and exc.status_code < 500 else "error",
            target_tenant_id=organization_id,
        )
        raise
    else:
        append_platform_operator_audit(
            actor_subject=operator.subject, action=action, outcome="success", target_tenant_id=organization_id
        )


def create_organization(payload, operator):
    organization_id = f"org_{uuid4()}"
    now = datetime.now(timezone.utc)
    try:
        with (
            with_principal(
                PrincipalContext(tenant_id=organization_id, user_id=operator.subject, actor_type="operator")
            ),
            SessionLocal.begin() as db,
        ):
            org = OrganizationModel(
                id=organization_id,
                slug=payload.slug,
                name=payload.name,
                allowed_email_domain=payload.allowed_email_domain,
                staff_auth_mode="password",
                created_at=now,
            )
            db.add(org)
            db.add(
                TenantConfigModel(
                    tenant_id=organization_id,
                    status="active",
                    isolation_tier="shared",
                    portal_features=["dashboard", "team"],
                )
            )
            db.add(TenantPublicProfileModel(tenant_id=organization_id, display_name=payload.name))
            db.flush()
            append_operator_audit_in_session(
                db,
                actor_subject=operator.subject,
                action="organization_create",
                outcome="success",
                target_tenant_id=organization_id,
            )
            return OrgCreateResponse(
                **public_organization(org).model_dump(),
                organization_id=organization_id,
                created_at=now,
                portal_features=["dashboard", "team"],
            )
    except IntegrityError:
        raise HTTPException(409, "Organization slug already exists") from None


def _audit(db, actor, organization_id, action, membership_id):
    if isinstance(actor, PlatformOperatorContext):
        append_operator_audit_in_session(
            db, actor_subject=actor.subject, action=action, outcome="success", target_tenant_id=organization_id
        )
    else:
        store.audit_logs.append_in_session(
            db,
            {
                "tenant_id": organization_id,
                "actor_role": actor.role,
                "action": action,
                "resource_type": "membership",
                "resource_id": membership_id,
                "metadata": {"actor_id": actor.user_id},
            },
        )


def member_in_org(db, organization_id, membership_id, *, lock=False):
    query = select(MembershipModel).where(
        MembershipModel.organization_id == organization_id,
        MembershipModel.id == membership_id,
        MembershipModel.role.in_(WS23_ROLES),
    )
    member = db.scalar(query.with_for_update() if lock else query)
    if member is None:
        raise HTTPException(404, "Staff member not found")
    return member


def _member_dto(db, member, email, now):
    valid = db.scalar(
        select(StaffSetupTokenModel.id).where(
            StaffSetupTokenModel.tenant_id == member.organization_id,
            StaffSetupTokenModel.membership_id == member.id,
            StaffSetupTokenModel.consumed_at.is_(None),
            StaffSetupTokenModel.revoked_at.is_(None),
            StaffSetupTokenModel.expires_at > now,
        )
    )
    state = (
        "disabled" if not member.is_active else "active" if member.password_hash else "pending" if valid else "expired"
    )
    return OrgStaffMember(
        membership_id=member.id, email=email, role=member.role, status=state, last_signed_in_at=member.last_signed_in_at
    )


def staff_identities(organization_id):
    # Identities remain authoritative in the shared plane after tenant migration.
    with SessionLocal() as identity_db:
        return identity_db.execute(
            select(MembershipModel, UserModel.email)
            .join(UserModel, UserModel.id == MembershipModel.user_id)
            .where(MembershipModel.organization_id == organization_id, MembershipModel.role.in_(WS23_ROLES))
            .order_by(MembershipModel.created_at, MembershipModel.id)
        ).all()


def list_staff(db, organization_id, *, identities):
    now = datetime.now(timezone.utc)
    return OrgStaffListResponse(items=[_member_dto(db, member, email, now) for member, email in identities])


def _revoke_links(db, member, now):
    db.execute(
        update(StaffSetupTokenModel)
        .where(
            StaffSetupTokenModel.tenant_id == member.organization_id,
            StaffSetupTokenModel.membership_id == member.id,
            StaffSetupTokenModel.consumed_at.is_(None),
            StaffSetupTokenModel.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )


_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?")


@lru_cache(maxsize=16)
def _portal_origin(base_url: str):
    if not base_url:
        raise HTTPException(503, "AIW_APP_BASE_URL is not configured")
    try:
        parsed = urlsplit(base_url)
        hostname = (parsed.hostname or "").removesuffix(".")
        port = parsed.port
        base = {"localhost": "localhost", "127.0.0.1": "localhost", "test": "test", "testserver": "test"}.get(hostname)
        if hostname.startswith("app.") and all(
            _HOST_LABEL.fullmatch(label)
            for label in hostname[4:].split(".")
        ):
            base = hostname.removeprefix("app.")
        if (
            not base
            or parsed.scheme not in {"http", "https"}
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError
    except ValueError:
        raise HTTPException(
            503,
            "AIW_APP_BASE_URL must be an HTTP(S) origin with an app.<base>, localhost, 127.0.0.1, test, or testserver host",
        ) from None
    return parsed.scheme, base, port


def org_portal_url(slug: str, path: str) -> str:
    scheme, base, port = _portal_origin((get_settings().app_base_url or "").strip())
    authority = f"{slug}.{base}" + (f":{port}" if port is not None else "")
    return f"{scheme}://{authority}{path}"


def _new_link(db, org, member, email, actor):
    if not member.is_active:
        raise HTTPException(409, "Staff member is disabled")
    now = datetime.now(timezone.utc)
    _revoke_links(db, member, now)
    token = secrets.token_urlsafe(32)
    expires = now + timedelta(days=7)
    db.add(
        StaffSetupTokenModel(
            id=str(uuid4()),
            tenant_id=org.id,
            membership_id=member.id,
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            created_by=actor.subject if isinstance(actor, PlatformOperatorContext) else actor.user_id,
            created_by_actor_type="operator" if isinstance(actor, PlatformOperatorContext) else "staff",
            created_at=now,
            expires_at=expires,
        )
    )
    db.flush()
    _audit(db, actor, org.id, "staff_setup_link_create", member.id)
    return StaffSetupLinkResponse(
        membership_id=member.id,
        email=email,
        setup_url=org_portal_url(org.slug, f"/setup/{token}"),
        expires_at=expires,
    )


def add_staff(organization_id, payload, actor):
    try:
        with shared_portal_session(organization_id, write=True) as db:
            org = registered_organization(db, organization_id)
            email = check_email_domain(org, payload.email)
            user = db.scalar(select(UserModel).where(UserModel.email == email))
            if user is None:
                # A global user can join multiple organizations simultaneously.
                from sqlalchemy.dialects.postgresql import insert

                db.execute(
                    insert(UserModel)
                    .values(id=str(uuid4()), email=email, display_name=email.split("@")[0])
                    .on_conflict_do_nothing(index_elements=["email"])
                )
                user = db.scalar(select(UserModel).where(UserModel.email == email))
            if not user.is_active:
                raise HTTPException(409, {"error_code": "user_inactive", "detail": "User is inactive"})
            member = MembershipModel(
                id=str(uuid4()), user_id=user.id, organization_id=organization_id, role=payload.role, is_active=True
            )
            db.add(member)
            db.flush()
            link = _new_link(db, org, member, email, actor)
            return OrgStaffCreateResponse(**link.model_dump())
    except IntegrityError:
        raise HTTPException(409, {
            "error_code": "staff_exists", "detail": "Staff membership already exists",
        }) from None


def new_setup_link(organization_id, membership_id, actor):
    with shared_portal_session(organization_id, write=True) as db:
        member = member_in_org(db, organization_id, membership_id, lock=True)
        org = registered_organization(db, organization_id)
        user = db.get(UserModel, member.user_id)
        return _new_link(db, org, member, user.email, actor)


def lock_admins_then_member(db, organization_id, lock_member):
    """Lock for a membership change; return the locked member and the active admin count."""
    # Lock the organization before memberships to serialize with status changes.
    db.scalar(
        select(OrganizationModel.id)
        .where(OrganizationModel.id == organization_id)
        .with_for_update(read=True, key_share=True)
    )
    # Lock admins in one order before the target so concurrent disables
    # cannot both remove the last two admins or deadlock each other.
    active_admin_ids = db.scalars(
        select(MembershipModel.id)
        .where(
            MembershipModel.organization_id == organization_id,
            MembershipModel.role == "org_admin",
            MembershipModel.is_active.is_(True),
        )
        .order_by(MembershipModel.id)
        .with_for_update()
    ).all()
    return lock_member(), len(active_admin_ids)


def refuse_last_admin_removal(member, active_admins):
    if member.is_active and member.role == "org_admin" and active_admins <= 1:
        raise HTTPException(409, {
            "error_code": "last_org_admin", "detail": "Cannot disable the last active org admin",
        })


def end_member_access(db, member):
    member.is_active = False
    member.auth_version += 1
    _revoke_links(db, member, datetime.now(timezone.utc))


def disable_staff(organization_id, membership_id, actor):
    with shared_portal_session(organization_id, write=True) as db:
        member, active_admins = lock_admins_then_member(
            db, organization_id, lambda: member_in_org(db, organization_id, membership_id, lock=True)
        )
        if not isinstance(actor, PlatformOperatorContext) and member.user_id == actor.user_id:
            raise HTTPException(409, {
                "error_code": "cannot_disable_self", "detail": "Cannot disable your own membership",
            })
        refuse_last_admin_removal(member, active_admins)
        end_member_access(db, member)
        _audit(db, actor, organization_id, "staff_disable", member.id)
        return _member_dto(db, member, db.get(UserModel, member.user_id).email, datetime.now(timezone.utc))
