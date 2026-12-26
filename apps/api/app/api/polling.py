import hashlib
import json
from uuid import UUID, uuid4

from fastapi import Request, Response

from app.core.config import get_settings
from app.core.security import UserContext


def poll_etag(version: str, session_id: UUID, user: UserContext, endpoint: str, *clock) -> str:
    identity = ("workspace-poll-v1", get_settings().git_sha, user.tenant_id, user.user_id,
                user.role, str(session_id), endpoint, version, clock)
    return '"' + hashlib.sha256(json.dumps(identity, default=str).encode()).hexdigest() + '"'


def poll_not_modified(request: Request, etag: str) -> Response | None:
    # RFC 9110: If-None-Match on GET uses weak comparison, lists and '*'.
    candidates = request.headers.get("if-none-match", "").split(",")
    if any(value.strip().removeprefix("W/") in {etag, "*"} for value in candidates):
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "private, no-cache"})
    return None


def set_poll_etag(response: Response, etag: str, version: str, version_after_read: str) -> None:
    # Services read in several transactions. Never attach a reusable validator
    # to a body assembled across a concurrent write (including lazy freeze).
    # A unique validator is strong but deliberately cannot match the next poll.
    if version_after_read != version:
        etag = f'"{uuid4()}"'
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = "private, no-cache"
