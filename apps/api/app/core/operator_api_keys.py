"""Revocable platform-operator API keys.

A key is ``aiw_opk_`` plus 43 URL-safe characters (256 random bits). The
server returns it once and stores only its SHA-256 digest. Authentication
reads the one row matching that digest through a transaction-local setting,
before any principal exists. After the key is verified, one transaction under
the verified operator stamps ``last_used_at`` and appends the use row to the
platform operator audit chain; a failure there refuses the request.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException, status
from sqlalchemy import func, select, text, update

from app.core.config import get_settings
from app.core.principal_context import PlatformOperatorContext, with_principal
from app.db.platform_operator_audit import (
    append_operator_audit_in_session,
    append_platform_operator_audit,
)
from app.db.session import SessionLocal
from app.models.identity import OperatorApiKeyModel
from app.schemas.identity import OperatorApiKeyCreated, OperatorApiKeyRead

OPERATOR_API_KEY_PREFIX = "aiw_opk_"
_KEY_FORMAT = re.compile(r"aiw_opk_[A-Za-z0-9_-]{43}")
USE_ACTION = "operator_api_key_use"


def key_digest(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _read(row: OperatorApiKeyModel) -> OperatorApiKeyRead:
    return OperatorApiKeyRead(
        id=row.id, label=row.label, subject=row.subject, created_at=row.created_at,
        last_used_at=row.last_used_at, revoked_at=row.revoked_at, revoked_by=row.revoked_by,
    )


def _unavailable() -> Exception:
    from app.core.security import OperatorApiKeyUnavailable

    return OperatorApiKeyUnavailable("Operator API key authentication is unavailable")


def authenticate_operator_api_key(raw_key: str) -> PlatformOperatorContext | None:
    """Verify a presented key and record its use; None refuses it.

    Callers run this once per request: the auth middleware stores the result
    on ``request.state`` and the dependencies reuse it.
    """
    if _KEY_FORMAT.fullmatch(raw_key) is None:
        return None
    digest = key_digest(raw_key)
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT set_config('app.operator_api_key_digest', :digest, true)"), {"digest": digest})
            row = db.execute(
                select(
                    OperatorApiKeyModel.id, OperatorApiKeyModel.subject,
                    OperatorApiKeyModel.key_hash, OperatorApiKeyModel.revoked_at,
                ).where(OperatorApiKeyModel.key_hash == digest)
            ).one_or_none()
    except Exception as exc:
        raise _unavailable() from exc
    if row is None or not hmac.compare_digest(row.key_hash, digest):
        # Unknown keys write nothing, so unauthenticated callers cannot grow the global chain.
        return None
    operator = PlatformOperatorContext(subject=row.subject, api_key_id=row.id)
    allowed = row.revoked_at is None and row.subject in get_settings().platform_operator_emails
    try:
        if allowed and _record_use(operator):
            return operator
        append_platform_operator_audit(
            actor_subject=row.subject, action=USE_ACTION, outcome="denied", api_key_id=row.id,
        )
    except Exception as exc:
        raise _unavailable() from exc
    return None


def _record_use(operator: PlatformOperatorContext) -> bool:
    # The key is verified here, so the transaction may run as that operator.
    with with_principal(operator), SessionLocal() as db:
        stamped = db.execute(
            update(OperatorApiKeyModel)
            .where(OperatorApiKeyModel.id == operator.api_key_id, OperatorApiKeyModel.revoked_at.is_(None))
            .values(last_used_at=func.now())
        )
        if stamped.rowcount != 1:  # type: ignore[attr-defined]
            db.rollback()
            return False
        append_operator_audit_in_session(
            db, actor_subject=operator.subject, action=USE_ACTION, outcome="success",
            api_key_id=operator.api_key_id,
        )
        db.commit()
    return True


def create_operator_api_key(operator: PlatformOperatorContext, label: str) -> OperatorApiKeyCreated:
    key = OPERATOR_API_KEY_PREFIX + secrets.token_urlsafe(32)
    row = OperatorApiKeyModel(
        id=str(uuid4()), subject=operator.subject, label=label,
        key_hash=key_digest(key), created_at=datetime.now(timezone.utc),
    )
    with SessionLocal() as db:
        db.add(row)
        db.flush()
        append_operator_audit_in_session(
            db, actor_subject=operator.subject, action="operator_api_key_create", outcome="success",
            api_key_id=row.id,
        )
        created = OperatorApiKeyCreated(**_read(row).model_dump(), key=key)
        db.commit()
    return created


def list_operator_api_keys(operator: PlatformOperatorContext) -> list[OperatorApiKeyRead]:
    with SessionLocal() as db:
        rows = db.scalars(
            select(OperatorApiKeyModel).order_by(OperatorApiKeyModel.created_at.desc(), OperatorApiKeyModel.id)
        ).all()
        items = [_read(row) for row in rows]
        append_operator_audit_in_session(
            db, actor_subject=operator.subject, action="operator_api_key_list", outcome="success",
        )
        db.commit()
    return items


def revoke_operator_api_key(operator: PlatformOperatorContext, key_id: str) -> OperatorApiKeyRead:
    with SessionLocal() as db:
        row = db.scalar(select(OperatorApiKeyModel).where(OperatorApiKeyModel.id == key_id).with_for_update())
        if row is None or row.revoked_at is not None:
            append_operator_audit_in_session(
                db, actor_subject=operator.subject, action="operator_api_key_revoke", outcome="denied",
                api_key_id=row.id if row is not None else None,
            )
            db.commit()
            if row is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Operator API key not found")
            raise HTTPException(status.HTTP_409_CONFLICT, "Operator API key is already revoked")
        row.revoked_at = datetime.now(timezone.utc)
        row.revoked_by = operator.subject
        db.flush()
        append_operator_audit_in_session(
            db, actor_subject=operator.subject, action="operator_api_key_revoke", outcome="success",
            api_key_id=row.id,
        )
        revoked = _read(row)
        db.commit()
    return revoked
