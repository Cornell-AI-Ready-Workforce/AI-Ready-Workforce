from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import create_engine, delete, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.dev_cleanup_target import require_local_cleanup_target
from app.core.runtime_mode import is_production, parse_runtime_env
from app.core.principal_context import PrincipalContext, with_principal
from app.db.base import Base
from app.db.session import SessionLocal, database_engine_kwargs, engine
from app.models.assessments import ScenarioRegistrationModel
from app.models.identity import MembershipModel, StaffSetupTokenModel, UserModel
from app.models.organizations import OrganizationModel
from app.services.org_directory import ensure_membership, ensure_organization, ensure_user, list_organizations

DEMO_ORGANIZATION_ID = "org_aiw-demo"
DEMO_ORG_SLUG = "aiw-demo"
DEMO_ORG_NAME = "AIW Demo"
DEMO_USER_IDS = {
    "aiw_demo_admin",
    "aiw_demo_hiring_manager",
    "aiw_demo_hiring_specialist",
}

OWNER_CLEANUP_HINT = "Run `make demo-org-cleanup`, which applies cleanup on AIW_DATABASE_OWNER_URL."


class DevOrgCleanupError(RuntimeError):
    """Cleanup cannot safely remove the selected organizations."""


@dataclass(frozen=True)
class DevOrgCleanupResult:
    dry_run: bool
    seeded_demo_org: bool
    removed_slugs: list[str]
    removed_tenant_ids: list[str]
    kept_slugs: list[str]
    removed_user_ids: list[str]


def _require_dev_cleanup_allowed() -> None:
    if is_production(parse_runtime_env(os.getenv("AIW_RUNTIME_ENV"))):
        raise RuntimeError("Refusing to clean dev organizations when AIW_RUNTIME_ENV=production")
    settings = get_settings()
    if not settings.dev_portal_enabled:
        raise RuntimeError("Refusing to clean dev organizations when AIW_DEV_PORTAL_ENABLED=false")
    try:
        require_local_cleanup_target(engine.url, settings.database_owner_url)
    except ValueError as exc:
        raise DevOrgCleanupError(str(exc)) from None


def _seed_demo_org() -> None:
    ensure_organization(DEMO_ORGANIZATION_ID, slug=DEMO_ORG_SLUG, name=DEMO_ORG_NAME)
    ensure_user("aiw_demo_admin", email="admin@aiw-demo.test", display_name="AIW Demo Admin")
    ensure_user("aiw_demo_hiring_manager", email="manager@aiw-demo.test", display_name="AIW Demo Hiring Manager")
    ensure_user("aiw_demo_hiring_specialist", email="specialist@aiw-demo.test", display_name="AIW Demo Hiring Specialist")
    ensure_membership(organization_id=DEMO_ORGANIZATION_ID, user_id="aiw_demo_admin", role="admin")
    ensure_membership(
        organization_id=DEMO_ORGANIZATION_ID,
        user_id="aiw_demo_hiring_manager",
        role="hiring_manager",
    )
    ensure_membership(
        organization_id=DEMO_ORGANIZATION_ID,
        user_id="aiw_demo_hiring_specialist",
        role="hiring_specialist",
    )


def _cleanup_principal(tenant_id: str) -> PrincipalContext:
    # Operator, not dev_bootstrap: scenario_registrations RLS admits only operator actors.
    return PrincipalContext(tenant_id=tenant_id, user_id="dev_org_cleanup", actor_type="operator")


def _scope_transaction_to_tenant(db, tenant_id: str) -> None:
    # Same GUCs the session listener sets at transaction begin. Cleanup switches tenants
    # inside one transaction, so it sets them here from the cleanup principal.
    principal = _cleanup_principal(tenant_id)
    if db.get_bind().dialect.name == "postgresql":
        db.execute(
            text("SELECT set_config('app.current_tenant_id', :tenant, true), set_config('app.actor_type', :actor, true)"),
            {"tenant": principal.tenant_id, "actor": principal.actor_type},
        )


def _delete_tenant_scoped_rows(db, tenant_ids: list[str]) -> None:
    """Delete local dev rows keyed by tenant_id in dependency-safe order.

    Tables go dependents-first across all tenants inside the caller's single
    transaction, so a failure rolls back every tenant. Each table is read and
    deleted under each tenant's principal so forced RLS shows that tenant's
    rows. Tables with no rows for the tenant are skipped, so a role without
    DELETE on an append-only table can still clean a tenant that never wrote
    to it. Any row the role cannot delete raises.
    """
    for table in reversed(Base.metadata.sorted_tables):
        if table.c.get("tenant_id") is None:
            continue
        for tenant_id in tenant_ids:
            _scope_transaction_to_tenant(db, tenant_id)
            predicate = table.c.tenant_id == tenant_id
            visible = db.execute(select(func.count()).select_from(table).where(predicate)).scalar_one()
            if not visible:
                continue
            try:
                deleted = db.execute(delete(table).where(predicate)).rowcount
            except DBAPIError as exc:
                if getattr(exc.orig, "sqlstate", None) != "42501":  # insufficient_privilege
                    raise
                raise DevOrgCleanupError(
                    f"Database role has no DELETE on {table.name}, which holds {visible} rows "
                    f"for tenant {tenant_id}. {OWNER_CLEANUP_HINT}"
                ) from exc
            if deleted != visible:
                raise DevOrgCleanupError(
                    f"Deleted {deleted} of {visible} {table.name} rows for tenant {tenant_id}; "
                    f"row-level security blocked the rest. {OWNER_CLEANUP_HINT}"
                )


def _non_demo_tenant_scoped_ids(db) -> list[str]:
    tenant_ids: set[str] = set()
    for table in Base.metadata.sorted_tables:
        tenant_column = table.c.get("tenant_id")
        if tenant_column is None:
            continue
        tenant_ids.update(
            tenant_id
            for tenant_id in db.execute(
                select(tenant_column).where(tenant_column.is_not(None)).distinct()
            ).scalars()
            if tenant_id != DEMO_ORGANIZATION_ID
        )
    return sorted(tenant_ids)


def _bypasses_rls(db: Session) -> bool:
    if db.get_bind().dialect.name != "postgresql":
        return True
    return db.execute(
        text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")
    ).scalar_one()


@contextmanager
def _all_tenants_session() -> Iterator[Session]:
    """Yield a session that sees every tenant's rows.

    Orphan discovery reads tenant_id across all tenants. Forced RLS hides those
    rows from the runtime role, so discovery falls back to AIW_DATABASE_OWNER_URL
    and refuses any role that does not bypass RLS.
    """
    with SessionLocal() as db:
        if _bypasses_rls(db):
            yield db
            return
    owner_url = get_settings().database_owner_url
    if not owner_url:
        raise DevOrgCleanupError(
            "Dev organization cleanup needs AIW_DATABASE_OWNER_URL: forced RLS hides "
            "other tenants' rows from the runtime role."
        )
    owner_engine = create_engine(owner_url, **database_engine_kwargs(owner_url))
    try:
        with Session(owner_engine) as db:
            if not _bypasses_rls(db):
                raise DevOrgCleanupError(
                    "AIW_DATABASE_OWNER_URL role is not superuser or BYPASSRLS, so forced RLS "
                    "would hide other tenants' rows from cleanup discovery."
                )
            yield db
    finally:
        owner_engine.dispose()


def _extra_demo_user_ids(db) -> set[str]:
    return set(
        db.execute(
            select(MembershipModel.user_id).where(
                MembershipModel.organization_id == DEMO_ORGANIZATION_ID,
                MembershipModel.user_id.not_in(DEMO_USER_IDS),
            )
        ).scalars()
    )


def _orphaned_user_ids_after_tenant_cleanup(db, tenant_ids: list[str]) -> set[str]:
    if not tenant_ids:
        return set()
    candidate_user_ids = set(
        db.execute(
            select(MembershipModel.user_id).where(MembershipModel.organization_id.in_(tenant_ids))
        ).scalars()
    )
    if not candidate_user_ids:
        return set()
    remaining_user_ids = set(
        db.execute(
            select(MembershipModel.user_id).where(
                MembershipModel.user_id.in_(candidate_user_ids),
                MembershipModel.organization_id.not_in(tenant_ids),
            )
        ).scalars()
    )
    return candidate_user_ids - remaining_user_ids


def _user_ids_targeted_for_cleanup(*, tenant_ids: list[str]) -> list[str]:
    with SessionLocal() as db:
        user_ids = _orphaned_user_ids_after_tenant_cleanup(db, tenant_ids)
        user_ids.update(_extra_demo_user_ids(db))
        return sorted(user_ids)


def _tenant_ids_targeted_for_cleanup(*, removed_org_ids: list[str]) -> list[str]:
    with _all_tenants_session() as db:
        return sorted({*removed_org_ids, *_non_demo_tenant_scoped_ids(db)})


def _remove_orphaned_users(db, candidate_user_ids: set[str]) -> list[str]:
    if not candidate_user_ids:
        return []
    remaining_user_ids = set(
        db.execute(
            select(MembershipModel.user_id).where(MembershipModel.user_id.in_(candidate_user_ids))
        ).scalars()
    )
    removed_user_ids = sorted(candidate_user_ids - remaining_user_ids)
    if removed_user_ids:
        db.execute(delete(UserModel).where(UserModel.id.in_(removed_user_ids)))
    return removed_user_ids


def _remove_tenants(*, tenant_ids: list[str], removed_org_ids: list[str]) -> list[str]:
    """Delete tenant rows, organizations, and orphaned users in one transaction."""
    with SessionLocal() as db:
        candidate_user_ids = set(
            db.execute(
                select(MembershipModel.user_id).where(MembershipModel.organization_id.in_(tenant_ids))
            ).scalars()
        )
        _delete_tenant_scoped_rows(db, tenant_ids)
        if removed_org_ids:
            db.execute(delete(OrganizationModel).where(OrganizationModel.id.in_(removed_org_ids)))
        removed_user_ids = _remove_orphaned_users(db, candidate_user_ids)
        db.commit()
        return removed_user_ids


def _prune_demo_members_to_seeded_staff() -> list[str]:
    # staff_setup_tokens is under forced RLS; without the tenant principal the delete matches nothing.
    with with_principal(_cleanup_principal(DEMO_ORGANIZATION_ID)), SessionLocal() as db:
        extra_user_ids = _extra_demo_user_ids(db)
        if not extra_user_ids:
            return []
        db.execute(
            delete(StaffSetupTokenModel).where(
                StaffSetupTokenModel.tenant_id == DEMO_ORGANIZATION_ID,
                StaffSetupTokenModel.membership_id.in_(
                    select(MembershipModel.id).where(
                        MembershipModel.organization_id == DEMO_ORGANIZATION_ID,
                        MembershipModel.user_id.in_(extra_user_ids),
                    )
                ),
            )
        )
        db.execute(
            delete(MembershipModel).where(
                MembershipModel.organization_id == DEMO_ORGANIZATION_ID,
                MembershipModel.user_id.not_in(DEMO_USER_IDS),
            )
        )
        removed_user_ids = _remove_orphaned_users(db, extra_user_ids)
        db.commit()
        return removed_user_ids


def cleanup_dev_organizations(*, dry_run: bool = True) -> DevOrgCleanupResult:
    _require_dev_cleanup_allowed()

    organizations = list_organizations(include_scenario_library=True)
    existing_ids = {org.organization_id for org in organizations}
    seed_demo_org = DEMO_ORGANIZATION_ID not in existing_ids
    kept_ids = {DEMO_ORGANIZATION_ID}
    with SessionLocal() as db:
        library = select(OrganizationModel.id).where(OrganizationModel.is_scenario_library.is_(True))
        kept_ids.update(db.scalars(library))
    removable = [org for org in organizations if org.organization_id not in kept_ids]
    removed_org_ids = [org.organization_id for org in removable]
    removed_slugs = [org.slug for org in removable]
    removed_tenant_ids = _tenant_ids_targeted_for_cleanup(
        removed_org_ids=removed_org_ids,
    )
    # The tenant scan also finds rows outside the list of removable organizations.
    removed_tenant_ids = [tenant_id for tenant_id in removed_tenant_ids if tenant_id not in kept_ids]
    with with_principal(_cleanup_principal(DEMO_ORGANIZATION_ID)), SessionLocal() as db:
        restricted = select(ScenarioRegistrationModel.id).where(
            ScenarioRegistrationModel.organization_id.in_(removed_tenant_ids)
        ).limit(1)
        if db.scalar(restricted) is not None:
            raise DevOrgCleanupError(
                "Cleanup refused. Reassign the restricted scenario before removing its recipient organization."
            )
    removed_user_ids = _user_ids_targeted_for_cleanup(tenant_ids=removed_tenant_ids)

    if dry_run:
        kept_slugs = sorted(
            org.slug
            for org in organizations
            if org.organization_id not in set(removed_org_ids)
        )
        if seed_demo_org:
            kept_slugs.append(DEMO_ORG_SLUG)
            kept_slugs.sort()
        return DevOrgCleanupResult(
            dry_run=True,
            seeded_demo_org=seed_demo_org,
            removed_slugs=removed_slugs,
            removed_tenant_ids=removed_tenant_ids,
            kept_slugs=kept_slugs,
            removed_user_ids=removed_user_ids,
        )

    tenant_ids_to_delete = removed_tenant_ids

    if removed_org_ids or tenant_ids_to_delete:
        removed_user_ids = _remove_tenants(tenant_ids=tenant_ids_to_delete, removed_org_ids=removed_org_ids)

    _seed_demo_org()
    removed_user_ids = sorted({*removed_user_ids, *_prune_demo_members_to_seeded_staff()})

    kept_slugs = sorted(org.slug for org in list_organizations(include_scenario_library=True))
    return DevOrgCleanupResult(
        dry_run=False,
        seeded_demo_org=seed_demo_org,
        removed_slugs=removed_slugs,
        removed_tenant_ids=removed_tenant_ids,
        kept_slugs=kept_slugs,
        removed_user_ids=removed_user_ids,
    )
