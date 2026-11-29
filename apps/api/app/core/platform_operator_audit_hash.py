from __future__ import annotations

import hashlib
from datetime import datetime

from app.core.audit_hash import normalize_timestamp


def compute_platform_operator_audit_hash(
    *,
    prev_hash: str,
    entry_id: str,
    actor_subject: str,
    action: str,
    outcome: str,
    target_tenant_id: str | None,
    request_id: str,
    created_at: datetime,
    api_key_id: str | None = None,
) -> str:
    payload = (
        f"{prev_hash}|{entry_id}|{actor_subject}|{action}|{outcome}|"
        f"{target_tenant_id or ''}|{request_id}|{normalize_timestamp(created_at)}"
    )
    # A row without an API key hashes exactly the bytes it hashed before the column existed.
    if api_key_id is not None:
        payload += f"|{api_key_id}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
