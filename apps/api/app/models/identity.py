from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.columns import _utc_now


class SSOStateModel(Base):
    """Phase 2B.2 — short-lived single-use SSO Authorization-Code state.

    Stores the per-handshake material the OIDC client needs to validate
    the IdP callback: the PKCE ``code_verifier``, the ``nonce`` we asked
    the IdP to echo back inside the ID token, the ``tenant_id`` we
    started the flow for, and the path the user wants to land on after
    auth completes. ``jti`` doubles as the OAuth ``state`` parameter and
    is the primary key so DB uniqueness gives us replay protection for
    free.

    Single-use semantics: the callback sets ``consumed_at`` with one
    conditional update (``consumed_at IS NULL`` and ``expires_at > now``)
    before it exchanges the code. A callback that matches no row rejects
    the exchange.
    """

    __tablename__ = "sso_state"

    jti: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    code_verifier: Mapped[str] = mapped_column(String(128))
    nonce: Mapped[str] = mapped_column(String(64))
    redirect_after_path: Mapped[str] = mapped_column(String(512), default="/dashboard")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now
    )


class UserModel(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class UserIdentityModel(Base):
    __tablename__ = "user_identities"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(100),
        ForeignKey("users.id"),
        index=True,
        nullable=False,
    )
    provider_identity: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
        nullable=False,
    )


class MembershipModel(Base):
    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_memberships_tenant_id_id"),
        Index("uq_memberships_ws23_user", "tenant_id", "user_id", unique=True,
              postgresql_where=text("role IN ('org_admin', 'org_staff')"),
              sqlite_where=text("role IN ('org_admin', 'org_staff')")),
        CheckConstraint("(password_hash IS NULL) = (password_set_at IS NULL)", name="ck_memberships_password_pair"),
        CheckConstraint("auth_version >= 0", name="ck_memberships_auth_version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(100), index=True)
    organization_id: Mapped[str] = mapped_column("tenant_id", String(100), index=True)
    role: Mapped[str] = mapped_column(String(64), index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    password_set_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_signed_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    auth_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class StaffSetupTokenModel(Base):
    __tablename__ = "staff_setup_tokens"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "membership_id"], ["memberships.tenant_id", "memberships.id"],
                             name="fk_staff_setup_tokens_tenant_membership", ondelete="RESTRICT"),
        Index("ix_staff_setup_tokens_tenant_membership", "tenant_id", "membership_id"),
        Index("uq_staff_setup_tokens_unused", "tenant_id", "membership_id", unique=True,
              postgresql_where=text("consumed_at IS NULL AND revoked_at IS NULL"),
              sqlite_where=text("consumed_at IS NULL AND revoked_at IS NULL")),
        CheckConstraint("expires_at > created_at", name="ck_staff_setup_tokens_expiry"),
        CheckConstraint("created_by_actor_type IN ('staff', 'operator')", name="ck_staff_setup_tokens_actor"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    membership_id: Mapped[str] = mapped_column(String(36))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_by: Mapped[str] = mapped_column(String(100))
    created_by_actor_type: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SyntheticStaffAccessModel(Base):
    """Single committed synthetic-staging staff-token issuance per tenant."""

    __tablename__ = "synthetic_staff_access"

    tenant_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[str] = mapped_column(String(100), index=True)
    membership_id: Mapped[str] = mapped_column(String(36), index=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class OperatorApiKeyModel(Base):
    """Revocable platform-operator API key; only the SHA-256 digest of the key is stored.

    Global operator state: forced RLS admits only verified platform operators,
    plus a SELECT-only lookup by the digest of the presented key during authentication.
    """

    __tablename__ = "operator_api_keys"
    __table_args__ = (
        # PostgreSQL-only SQL; isolated SQLite planes build every table from this metadata.
        CheckConstraint(
            "char_length(btrim(label)) BETWEEN 1 AND 100", name="ck_operator_api_keys_label"
        ).ddl_if(dialect="postgresql"),
        CheckConstraint(
            "key_hash ~ '^[0-9a-f]{64}$'", name="ck_operator_api_keys_key_hash"
        ).ddl_if(dialect="postgresql"),
        CheckConstraint("(revoked_at IS NULL) = (revoked_by IS NULL)", name="ck_operator_api_keys_revoked"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    subject: Mapped[str] = mapped_column(String(255))
    label: Mapped[str] = mapped_column(String(100))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[str | None] = mapped_column(String(255), nullable=True)


class OrgInviteModel(Base):
    __tablename__ = "org_invites"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    organization_id: Mapped[str] = mapped_column("tenant_id", String(100), index=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    role: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), index=True)
    invite_token_hash: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        index=True,
    )
    invited_by_user_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    accepted_by_user_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: _utc_now() + timedelta(days=14),
    )
