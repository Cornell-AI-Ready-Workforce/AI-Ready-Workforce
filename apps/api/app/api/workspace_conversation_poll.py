"""Conversation validators expire when an unfinished turn can become orphaned.

A turn validator also covers the turn's live progress entry, which changes without a database write (L530).
"""
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import Request

from app.api.polling import poll_etag
from app.core.security import UserContext
from app.services.candidate_workspace_turn.lifecycle import assistant_turn_orphan_expires_at
from app.services.candidate_workspace_turn.progress_view import live_turn_progress


def conversation_turn_etag(
    version: str, session_id: UUID, user: UserContext, expiry: datetime, live: dict[str, Any] | None,
) -> str:
    etag = poll_etag(version, session_id, user, "conversation", expiry, live)
    return f'{etag[:-1]};expires={expiry.isoformat()}"'


def active_turn_etag(
    version: str, session_id: UUID, user: UserContext, started_at: datetime, live: dict[str, Any] | None,
) -> str:
    """The validator of a body with an active turn expires when the turn can become orphaned."""
    return conversation_turn_etag(version, session_id, user, assistant_turn_orphan_expires_at(started_at), live)


def conversation_poll_etag(request: Request, version: str, session_id: UUID, user: UserContext) -> str:
    candidates: list[tuple[str, datetime]] = []
    for value in request.headers.get("if-none-match", "").split(","):
        candidate = value.strip().removeprefix("W/")
        _, separator, raw_expiry = candidate.removesuffix('"').partition(";expires=")
        if not separator:
            continue
        try:
            expiry = datetime.fromisoformat(raw_expiry)
        except ValueError:
            continue
        if expiry.tzinfo is None or datetime.now(timezone.utc) >= expiry:
            continue
        candidates.append((candidate, expiry))
    if candidates:
        # One live read per request, however many validators the client sends.
        live = live_turn_progress(str(session_id), tenant_id=user.tenant_id)
        for candidate, expiry in candidates:
            expected = conversation_turn_etag(version, session_id, user, expiry, live)
            if candidate == expected:
                return expected
    return poll_etag(version, session_id, user, "conversation")
