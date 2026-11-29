from __future__ import annotations

import base64
import hashlib
import hmac
from uuid import UUID

from app.core.token_secrets import get_assessment_token_secret


ORG_INVITE_TOKEN_PLACEHOLDER = "__AIW_ORG_INVITE_TOKEN__"


def hash_org_invite_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def derive_org_invite_token(
    *,
    invite_id: UUID,
    delivery_id: UUID,
) -> str:
    message = f"org-invite-token:v1:{invite_id}:{delivery_id}"
    digest = hmac.new(
        get_assessment_token_secret().encode("utf-8"),
        message.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
