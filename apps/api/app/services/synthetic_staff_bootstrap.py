from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.core.runtime_mode import (
    RuntimeMode,
    RuntimeModeConfigError,
    is_production,
    parse_runtime_env,
    parse_strict_env_bool,
    parse_synthetic_staging,
)
from app.db.session import SessionLocal
from app.models.identity import (
    MembershipModel,
    SyntheticStaffAccessModel,
    UserModel,
)
from app.models.organizations import (
    OrganizationModel,
)
from app.core.staff_identity import SYNTHETIC_STAFF_TOKEN_PREFIX, _as_utc


SYNTHETIC_STAFF_USER_ID = "synthetic_staging_gate_admin"
SYNTHETIC_STAFF_EMAIL = "synthetic-staging-gate-admin@aiw.invalid"
SYNTHETIC_STAFF_DISPLAY_NAME = "Synthetic Staging Gate Admin"
SYNTHETIC_STAFF_TOKEN_TTL = timedelta(days=7)
SYNTHETIC_STAFF_REVOKED_VALUE = "REVOKED"

_HANDOFF_ARN_PATTERN = re.compile(
    r"^arn:aws(?:-[a-z0-9]+)?:secretsmanager:"
    r"(?P<region>[a-z]{2}-[a-z]+-\d):(?P<account>\d{12}):"
    r"secret:aiw/staging/synthetic-staff-token-[A-Za-z0-9/_+=.@-]+$"
)

SecretWriter = Callable[..., None]


class SyntheticStaffBootstrapError(RuntimeError):
    """Raised when synthetic staff issuance or revocation cannot complete."""


@dataclass(frozen=True)
class SyntheticStaffBootstrapConfig:
    runtime_env: RuntimeMode
    deploy_tier: str
    synthetic_staging: bool
    bootstrap_auth_enabled: bool
    tenant_id: str
    tenant_slug: str
    handoff_secret_arn: str
    aws_region: str
    aws_account_id: str

    @classmethod
    def from_environ(
        cls,
        environ: Mapping[str, str],
    ) -> SyntheticStaffBootstrapConfig:
        try:
            runtime_env = parse_runtime_env(environ.get("AIW_RUNTIME_ENV"))
            synthetic_staging = parse_synthetic_staging(environ.get("AIW_SYNTHETIC_STAGING"))
        except RuntimeModeConfigError as exc:
            raise SyntheticStaffBootstrapError(str(exc)) from exc
        return cls(
            runtime_env=runtime_env,
            deploy_tier=str(environ.get("AIW_DEPLOY_TIER", "")).strip(),
            synthetic_staging=synthetic_staging,
            bootstrap_auth_enabled=_strict_env_bool(
                environ,
                "AIW_BOOTSTRAP_AUTH_ENABLED",
            ),
            tenant_id=str(
                environ.get("AIW_DEDICATED_TENANT_ID", "")
            ).strip(),
            tenant_slug=str(
                environ.get("AIW_DEDICATED_TENANT_SLUG", "")
            ).strip(),
            handoff_secret_arn=str(
                environ.get("AIW_SYNTHETIC_STAFF_TOKEN_SECRET_ARN", "")
            ).strip(),
            aws_region=str(environ.get("AIW_AWS_REGION", "")).strip(),
            aws_account_id=str(
                environ.get("AIW_AWS_ACCOUNT_ID", "")
            ).strip(),
        )


@dataclass(frozen=True)
class SyntheticStaffBootstrapResult:
    tenant_id: str
    user_id: str
    membership_id: str
    expires_at: datetime


def _strict_env_bool(environ: Mapping[str, str], name: str) -> bool:
    parsed = parse_strict_env_bool(environ.get(name, ""))
    if parsed is None:
        raise SyntheticStaffBootstrapError(
            f"{name} must be exactly true or false"
        )
    return parsed


def _validate_config(config: SyntheticStaffBootstrapConfig) -> None:
    if not is_production(config.runtime_env):
        raise SyntheticStaffBootstrapError(
            "runtime environment must be production"
        )
    if config.deploy_tier != "dedicated":
        raise SyntheticStaffBootstrapError("deploy tier must be dedicated")
    if config.synthetic_staging is not True:
        raise SyntheticStaffBootstrapError(
            "synthetic staging flag must be true"
        )
    if config.bootstrap_auth_enabled is not False:
        raise SyntheticStaffBootstrapError("bootstrap auth must be disabled")
    if not config.tenant_id:
        raise SyntheticStaffBootstrapError("dedicated tenant id is required")
    if not config.tenant_slug:
        raise SyntheticStaffBootstrapError("dedicated tenant slug is required")
    if not config.handoff_secret_arn:
        raise SyntheticStaffBootstrapError("handoff secret ARN is required")
    if not config.aws_region:
        raise SyntheticStaffBootstrapError("AWS region is required")
    if not config.aws_account_id:
        raise SyntheticStaffBootstrapError("AWS account id is required")
    if re.fullmatch(r"\d{12}", config.aws_account_id) is None:
        raise SyntheticStaffBootstrapError(
            "AWS account id must be 12 digits"
        )
    handoff_match = _HANDOFF_ARN_PATTERN.fullmatch(
        config.handoff_secret_arn
    )
    if handoff_match is None:
        raise SyntheticStaffBootstrapError(
            "handoff secret ARN must name the synthetic staging token secret"
        )
    if handoff_match.group("region") != config.aws_region:
        raise SyntheticStaffBootstrapError(
            "handoff secret ARN region must match AWS region"
        )
    if handoff_match.group("account") != config.aws_account_id:
        raise SyntheticStaffBootstrapError(
            "handoff secret ARN account must match AWS account id"
        )


def _write_secret(
    *,
    secret_id: str,
    secret_value: str,
    region: str,
) -> None:
    import boto3

    client = boto3.client("secretsmanager", region_name=region)
    client.put_secret_value(
        SecretId=secret_id,
        SecretString=secret_value,
    )


def _require_exact_tenant(
    db: Any,
    config: SyntheticStaffBootstrapConfig,
) -> OrganizationModel:
    organization = db.get(OrganizationModel, config.tenant_id)
    if organization is None:
        raise SyntheticStaffBootstrapError(
            "synthetic staging tenant does not exist"
        )
    if organization.slug != config.tenant_slug:
        raise SyntheticStaffBootstrapError(
            "synthetic staging tenant slug does not match"
        )
    return organization


def bootstrap_synthetic_staff(
    config: SyntheticStaffBootstrapConfig,
    *,
    secret_writer: SecretWriter = _write_secret,
    now: datetime | None = None,
) -> SyntheticStaffBootstrapResult:
    _validate_config(config)
    issued_at = _as_utc(now or datetime.now(timezone.utc))
    expires_at = issued_at + SYNTHETIC_STAFF_TOKEN_TTL
    membership_id = str(uuid4())
    raw_token = SYNTHETIC_STAFF_TOKEN_PREFIX + secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    with SessionLocal() as db:
        _require_exact_tenant(db, config)
        if db.get(SyntheticStaffAccessModel, config.tenant_id) is not None:
            raise SyntheticStaffBootstrapError(
                "synthetic staff bootstrap was already issued"
            )
        identity_collision = db.scalar(
            select(UserModel).where(
                or_(
                    UserModel.id == SYNTHETIC_STAFF_USER_ID,
                    UserModel.email == SYNTHETIC_STAFF_EMAIL,
                )
            )
        )
        if identity_collision is not None:
            raise SyntheticStaffBootstrapError(
                "synthetic staff identity already exists"
            )
        membership_collision = db.scalar(
            select(MembershipModel).where(
                MembershipModel.organization_id == config.tenant_id,
                MembershipModel.user_id == SYNTHETIC_STAFF_USER_ID,
            )
        )
        if membership_collision is not None:
            raise SyntheticStaffBootstrapError(
                "synthetic staff membership already exists"
            )

        db.add_all(
            [
                UserModel(
                    id=SYNTHETIC_STAFF_USER_ID,
                    email=SYNTHETIC_STAFF_EMAIL,
                    display_name=SYNTHETIC_STAFF_DISPLAY_NAME,
                    is_active=True,
                    created_at=issued_at,
                    updated_at=issued_at,
                ),
                MembershipModel(
                    id=membership_id,
                    user_id=SYNTHETIC_STAFF_USER_ID,
                    organization_id=config.tenant_id,
                    role="admin",
                    is_active=True,
                    created_at=issued_at,
                    updated_at=issued_at,
                ),
                SyntheticStaffAccessModel(
                    tenant_id=config.tenant_id,
                    token_hash=token_hash,
                    user_id=SYNTHETIC_STAFF_USER_ID,
                    membership_id=membership_id,
                    issued_at=issued_at,
                    expires_at=expires_at,
                    revoked_at=None,
                ),
            ]
        )
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise SyntheticStaffBootstrapError(
                "synthetic staff bootstrap conflicts with existing state"
            ) from exc
        handoff_failed = False
        try:
            secret_writer(
                secret_id=config.handoff_secret_arn,
                secret_value=raw_token,
                region=config.aws_region,
            )
        except Exception:
            db.rollback()
            handoff_failed = True
        if handoff_failed:
            raise SyntheticStaffBootstrapError(
                "synthetic staff token handoff failed"
            ) from None
        try:
            db.commit()
        except SQLAlchemyError as exc:
            db.rollback()
            raise SyntheticStaffBootstrapError(
                "synthetic staff database commit failed; handed-off token is inactive"
            ) from exc

    return SyntheticStaffBootstrapResult(
        tenant_id=config.tenant_id,
        user_id=SYNTHETIC_STAFF_USER_ID,
        membership_id=membership_id,
        expires_at=expires_at,
    )


def reissue_synthetic_staff(
    config: SyntheticStaffBootstrapConfig,
    *,
    secret_writer: SecretWriter = _write_secret,
    now: datetime | None = None,
) -> SyntheticStaffBootstrapResult:
    _validate_config(config)
    issued_at = _as_utc(now or datetime.now(timezone.utc))

    with SessionLocal() as db:
        _require_exact_tenant(db, config)
        access = db.scalar(
            select(SyntheticStaffAccessModel)
            .where(
                SyntheticStaffAccessModel.tenant_id == config.tenant_id
            )
            .with_for_update()
        )
        if access is None:
            return bootstrap_synthetic_staff(
                config,
                secret_writer=secret_writer,
                now=issued_at,
            )

        expires_at = issued_at + SYNTHETIC_STAFF_TOKEN_TTL
        raw_token = SYNTHETIC_STAFF_TOKEN_PREFIX + secrets.token_urlsafe(32)
        access.token_hash = hashlib.sha256(
            raw_token.encode("utf-8")
        ).hexdigest()
        access.issued_at = issued_at
        access.expires_at = expires_at
        access.revoked_at = None
        user = db.get(UserModel, access.user_id)
        membership = db.get(MembershipModel, access.membership_id)
        if user is not None:
            user.is_active = True
            user.updated_at = issued_at
        if membership is not None:
            membership.is_active = True
            membership.updated_at = issued_at
        user_id = access.user_id
        membership_id = access.membership_id
        try:
            db.commit()
        except SQLAlchemyError as exc:
            db.rollback()
            raise SyntheticStaffBootstrapError(
                "synthetic staff reissue database commit failed"
            ) from exc

    handoff_failed = False
    try:
        secret_writer(
            secret_id=config.handoff_secret_arn,
            secret_value=raw_token,
            region=config.aws_region,
        )
    except Exception:
        handoff_failed = True
    if handoff_failed:
        raise SyntheticStaffBootstrapError(
            "synthetic staff token handoff failed"
        ) from None

    return SyntheticStaffBootstrapResult(
        tenant_id=config.tenant_id,
        user_id=user_id,
        membership_id=membership_id,
        expires_at=expires_at,
    )


def revoke_synthetic_staff(
    config: SyntheticStaffBootstrapConfig,
    *,
    secret_writer: SecretWriter = _write_secret,
    now: datetime | None = None,
) -> None:
    _validate_config(config)
    revoked_at = _as_utc(now or datetime.now(timezone.utc))

    with SessionLocal() as db:
        _require_exact_tenant(db, config)
        access = db.scalar(
            select(SyntheticStaffAccessModel)
            .where(
                SyntheticStaffAccessModel.tenant_id == config.tenant_id
            )
            .with_for_update()
        )
        if access is None:
            raise SyntheticStaffBootstrapError(
                "synthetic staff access was never issued"
            )
        if access.revoked_at is None:
            access.revoked_at = revoked_at
            user = db.get(UserModel, access.user_id)
            membership = db.get(MembershipModel, access.membership_id)
            if user is not None:
                user.is_active = False
                user.updated_at = revoked_at
            if membership is not None:
                membership.is_active = False
                membership.updated_at = revoked_at
            try:
                db.commit()
            except SQLAlchemyError as exc:
                db.rollback()
                raise SyntheticStaffBootstrapError(
                    "synthetic staff revocation database commit failed"
                ) from exc

    handoff_clear_failed = False
    try:
        secret_writer(
            secret_id=config.handoff_secret_arn,
            secret_value=SYNTHETIC_STAFF_REVOKED_VALUE,
            region=config.aws_region,
        )
    except Exception:
        handoff_clear_failed = True
    if handoff_clear_failed:
        raise SyntheticStaffBootstrapError(
            "synthetic staff revocation committed but handoff clearing failed"
        ) from None
