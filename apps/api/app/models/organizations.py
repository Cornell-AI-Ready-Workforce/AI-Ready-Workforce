from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    JSON,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import ARRAY

from app.db.base import Base
from app.models.columns import _utc_now


class OrganizationModel(Base):
    __tablename__ = "organizations"
    __table_args__ = (
        Index("uq_organization_scenario_library", "is_scenario_library", unique=True, postgresql_where=text("is_scenario_library"), sqlite_where=text("is_scenario_library")),
        CheckConstraint("staff_auth_mode IN ('sso', 'password')", name="ck_organizations_staff_auth_mode"),
        CheckConstraint("staff_auth_mode != 'password' OR allowed_email_domain IS NOT NULL", name="ck_organizations_password_domain"),
        CheckConstraint("status IN ('active', 'suspended', 'archived')", name="ck_organizations_status"),
    )

    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(32), default="customer")
    allowed_email_domain: Mapped[str | None] = mapped_column(String(253), nullable=True)
    is_scenario_library: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    staff_auth_mode: Mapped[str] = mapped_column(String(16), default="sso", server_default="sso")
    study_entry_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    open_entry_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    study_completion_redirect_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    study_completion_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Suspended and archived refuse staff sign-in and new employee-link starts.
    status: Mapped[str] = mapped_column(Text, default="active", server_default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class TenantConfigModel(Base):
    """Per-tenant runtime configuration (Phase 1.6).

    One row per tenant. Versioned + audited: every mutation bumps
    ``config_version`` and emits an audit entry on the tenant's chain.
    Distinct from ``AdminPolicyModel`` (data-governance / retention) by
    deliberate separation — retention is not a review-workflow concern.
    """

    __tablename__ = "tenant_configs"

    tenant_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    config_version: Mapped[int] = mapped_column(Integer, default=1)
    schema_version: Mapped[str] = mapped_column(String(32), default="v1")
    status: Mapped[str] = mapped_column(String(32), default="active")
    isolation_tier: Mapped[str] = mapped_column(String(32), default="shared")
    data_residency: Mapped[str] = mapped_column(String(32), default="us")
    branding: Mapped[dict] = mapped_column(JSON, default=dict)
    ai_policy: Mapped[dict] = mapped_column(JSON, default=dict)
    review_policy: Mapped[dict] = mapped_column(JSON, default=dict)
    sso_config: Mapped[dict] = mapped_column(JSON, default=dict)
    integration_config: Mapped[dict] = mapped_column(JSON, default=dict)
    portal_features: Mapped[list[str]] = mapped_column(
        JSON().with_variant(ARRAY(Text), "postgresql"), default=lambda: ["dashboard", "team"],
        server_default=text("'{dashboard,team}'"),
    )
    updated_by_user_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TenantPublicProfileModel(Base):
    """Phase 2A.1c — materialized GLOBAL_SHARED public-profile snapshot.

    Holds the candidate-readable subset of TenantConfigModel: display
    name and branding. Refreshed
    inside the same transaction as ``PUT /v1/admin/tenant/config`` so the
    materialized row is always consistent with the operational config.

    Why GLOBAL_SHARED: the public-profile endpoint must serve unauthenticated
    candidate flows (Phase 2B candidate launch tokens, public branding
    pages). Reading from a TENANT_OWNED table requires a verified principal
    already; the materialization breaks that dependency without exposing
    operational tenant data.
    """

    __tablename__ = "tenant_public_profiles"

    tenant_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(255), default="")
    branding: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class TenantDatabaseRegistryModel(Base):
    """Phase 2B.5 — registry for tenants on the isolated-data tier.

    GLOBAL_SHARED, no RLS. Holds the per-tenant connection URL the
    ``app.db.router`` consults when ``tenant_config.isolation_tier =
    'isolated_data'``. ``kms_key_id`` is the per-tenant encryption key
    the ``tenant_storage`` layer uses for encrypted writes; nullable
    so the runtime can fall back to the shared key when not yet
    provisioned.
    """

    __tablename__ = "tenant_databases"

    tenant_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    connection_url: Mapped[str] = mapped_column(String(1024))
    kms_key_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    provisioned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now
    )
