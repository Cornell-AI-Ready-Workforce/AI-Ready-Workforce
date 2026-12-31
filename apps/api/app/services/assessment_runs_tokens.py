from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import UUID

from fastapi import HTTPException

from app.schemas.sessions import Session
from app.core.config import get_settings
from app.core.token_secrets import get_assessment_token_secret

from app.services.assessment_launch_tokens import (
    hash_assessment_launch_token,
)
from app.repositories.store import store
from app.core.assessment_runs_common import (
    ASSESSMENT_ATTEMPT_ROLE_BASELINE,
    ASSESSMENT_ATTEMPT_ROLE_FINAL_MEMO,
    ASSESSMENT_ATTEMPT_ROLE_SINGLE,
    ASSESSMENT_LAUNCH_LINK_TTL_DAYS,
    _now,
    _parse_datetime,
)


def _launch_expires_at(now: datetime) -> datetime:
    return now + timedelta(days=ASSESSMENT_LAUNCH_LINK_TTL_DAYS)


def _hash_token(token: str) -> str:
    return hash_assessment_launch_token(token)


def _launch_token_secret() -> str:
    return get_assessment_token_secret()


def _new_launch_token() -> str:
    return secrets.token_urlsafe(32)


COMPLETION_CODE_PREFIX = "AIW"


def _completion_code(session_id: UUID | str) -> str:
    """A deterministic, server-derived per-session completion code.

    Paid-panel platforms (Prolific etc.) verify participation by having the
    candidate paste this code back into the study page. It is derived from the
    session id with the launch-token secret so it is stable for a session,
    unique per session, and cannot be guessed or client-forged. The HMAC input
    carries a ``completion-code:`` domain prefix so these digests are separated
    from the launch-token hashes computed under the same secret. Format:
    ``AIW-XXXX-XXXX`` (base32, unambiguous, easy to transcribe).
    """
    secret = _launch_token_secret()
    message = f"completion-code:{session_id}"
    digest = hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).digest()
    body = base64.b32encode(digest).decode("ascii").rstrip("=")[:8]
    return f"{COMPLETION_CODE_PREFIX}-{body[:4]}-{body[4:8]}"


def _study_completion(tenant_id: str | None, run_id: UUID | str | None) -> tuple[str | None, str | None] | None:
    from app.repositories.org_study_completion import org_study_completion

    if not run_id:
        return None
    configured = org_study_completion(tenant_id, run_id) if tenant_id else None
    if configured is not None:
        return configured
    settings = get_settings()
    if settings.study_entry_run_id:
        try:
            if UUID(str(run_id)) == UUID(settings.study_entry_run_id):
                return settings.study_completion_redirect_url, settings.study_completion_code
        except ValueError:
            return None
    return None


def _require_survey_url(url: str | None) -> str:
    parts = urlsplit(url or "")
    if not url or parts.scheme != "https" or not parts.hostname:
        raise HTTPException(503, "study_redirect_unavailable")
    return url


def require_transfer_study_return(tenant_id: str, run_id: UUID) -> None:
    completion = _study_completion(tenant_id, run_id)
    _require_survey_url(completion[0] if completion else None)


def panel_completion_for_session(
    *,
    session_id: UUID | str,
    policy: dict[str, Any],
    run_id: UUID | str | None,
    attempt_role: str | None,
    task_count: int,
    external_ref: dict[str, Any] | None = None,
    tenant_id: str | None = None,
) -> tuple[str | None, str | None]:
    """Completion (code, redirect_url) for a panel-study session.

    Nothing surfaces on a baseline attempt — Attempt 1 must offer no exit
    while Attempt 2 is required (D87/D90). A deploy-configured study redirect
    applies only to the configured study run and carries the stored Connect
    identifiers back to the post-assessment survey. Without that redirect,
    the configured study code is returned. Everything else gets the
    platform-minted code and no redirect.
    """
    if not policy.get("panel_study"):
        return None, None
    if attempt_role == ASSESSMENT_ATTEMPT_ROLE_BASELINE:
        return None, None
    completion = _study_completion(tenant_id, run_id)
    terminal = attempt_role == ASSESSMENT_ATTEMPT_ROLE_FINAL_MEMO or (
        attempt_role == ASSESSMENT_ATTEMPT_ROLE_SINGLE and task_count == 1
    )
    if completion is not None and terminal:
        redirect_url, configured_code = completion
        if redirect_url:
            parts = urlsplit(redirect_url)
            dynamic_query_keys = {
                "participantId",
                "assignmentId",
                "projectId",
                "platformSessionId",
            }
            query = [
                (key, value)
                for key, value in parse_qsl(parts.query, keep_blank_values=True)
                if key not in dynamic_query_keys
            ]
            stored_ids = external_ref if isinstance(external_ref, dict) else {}
            for query_key, stored_key in (
                ("participantId", "participant_id"),
                ("assignmentId", "assignment_id"),
                ("projectId", "project_id"),
            ):
                value = stored_ids.get(stored_key)
                if value is not None and str(value):
                    query.append((query_key, str(value)))
            query.append(("platformSessionId", str(session_id)))
            return None, urlunsplit(
                parts._replace(query=urlencode(query))
            )
        return configured_code or _completion_code(session_id), None
    return _completion_code(session_id), None


def transfer_study_redirect(session: Session, participant: dict[str, Any]) -> str:
    # A minted code cannot replace the post-survey or reconnect its two responses.
    ref = (participant.get("launch_metadata") or {}).get("external_ref") or {}
    if not all(ref.get(key) for key in ("participant_id", "assignment_id", "project_id")):
        raise HTTPException(409, "study_reference_missing")
    _, url = panel_completion_for_session(
        session_id=session.id, policy=session.policy, run_id=participant["run_id"],
        attempt_role=participant["attempt_role"], task_count=2, external_ref=ref,
        tenant_id=session.tenant_id,
    )
    return _require_survey_url(url)


def _launch_link_expired(payload: dict[str, Any]) -> bool:
    launch_expires_at = _parse_datetime(payload.get("launch_expires_at"))
    return launch_expires_at is None or launch_expires_at <= _now()


def _launch_lifecycle_fields(payload: dict[str, Any], *, run_closed: bool | None = None) -> tuple[str, str | None, str | None]:
    metadata = payload.get("launch_metadata") or {}
    if payload.get("revoked_at"):
        return "blocked", "participant_revoked", "assessment participant access was revoked"
    if payload.get("session_id"):
        return "launched", None, None

    if metadata.get("expired_at") or _launch_link_expired(payload):
        return "expired", "link_expired", "assessment link expired"

    if run_closed is None:
        try:
            run_payload = store.assessment_runs.get(UUID(str(payload["run_id"])))
        except (KeyError, ValueError):
            run_payload = None
        run_closed = run_payload is not None and run_payload.get("status") == "closed"
    if run_closed:
        return "blocked", "run_closed", "assessment run is closed"

    return "ready", None, None
