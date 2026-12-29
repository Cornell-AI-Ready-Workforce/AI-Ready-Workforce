from __future__ import annotations

import base64
import hashlib
import hmac
from uuid import UUID

from app.core.token_secrets import get_assessment_token_secret


ASSESSMENT_LAUNCH_TOKEN_PLACEHOLDER = (
    "__AIW_ASSESSMENT_LAUNCH_TOKEN__"
)


def hash_assessment_launch_token(token: str) -> str:
    secret = get_assessment_token_secret()
    return hmac.new(
        secret.encode("utf-8"),
        token.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def closed_employee_digest(digest: str) -> str:
    # Keep all 32 bytes in the 64-character credential column. The prefix cannot match a live hex digest.
    return "closed:" + base64.urlsafe_b64encode(bytes.fromhex(digest)).decode("ascii")


def derive_study_entry_launch_token(
    *,
    run_id: UUID,
    connect_participant_id: str,
) -> str:
    """Deterministic launch token for study-URL entry (WS19 P-7).

    Derived from the run and the pseudonymous Connect participant id so a
    re-click of the same study link recomputes the same token and resumes the
    existing participant instead of minting a duplicate. Domain-separated from
    the other HMAC uses of the shared assessment-token secret.
    """
    message = f"study-entry-launch-token:v1:{run_id}:{connect_participant_id}"
    digest = hmac.new(
        get_assessment_token_secret().encode("utf-8"),
        message.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def derive_open_entry_launch_token(*, run_id: UUID, visitor_id: str) -> str:
    message = f"open-entry-launch-token:v1:{run_id}:{visitor_id}"
    digest = hmac.new(
        get_assessment_token_secret().encode("utf-8"),
        message.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def derive_assessment_launch_token(
    *,
    participant_id: UUID,
    delivery_id: UUID,
) -> str:
    message = (
        f"assessment-launch-token:v1:{participant_id}:{delivery_id}"
    )
    digest = hmac.new(
        get_assessment_token_secret().encode("utf-8"),
        message.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def derive_employee_launch_token(*, tenant_id: str, batch_id: str, participant_id: str) -> str:
    message = f'employee-link:v1:{tenant_id}:{batch_id}:{participant_id}'
    digest = hmac.new(get_assessment_token_secret().encode(), message.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode('ascii').rstrip('=')
