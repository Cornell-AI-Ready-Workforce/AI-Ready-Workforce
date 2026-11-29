from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.sql.sqltypes import DateTime as SADateTime


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _to_storage_key(key: Any) -> str:
    return str(key)


def _to_public_key(key: Any, *, uuid_keys: bool) -> Any:
    if not uuid_keys:
        return key
    return UUID(str(key))


def _to_db_value(column, value: Any) -> Any:
    if value is None:
        return None
    if isinstance(column.type, SADateTime):
        if isinstance(value, datetime):
            return value
        if isinstance(value, str):
            return datetime.fromisoformat(value)
    if isinstance(value, UUID):
        return str(value)
    return value


def _to_payload_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return value
