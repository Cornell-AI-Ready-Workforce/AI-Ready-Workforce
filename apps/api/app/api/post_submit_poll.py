from datetime import datetime
from uuid import UUID, uuid4

from fastapi import Request, Response

from app.api.polling import poll_etag, poll_not_modified as conditional_not_modified
from app.core.security import UserContext
from app.repositories.post_submit_poll import post_submit_poll_version


def read_poll_version(session_id: UUID, user: UserContext, endpoint: str, *,
                      pending_reply_cutoff: datetime | None = None) -> str | None:
    return post_submit_poll_version(str(session_id), tenant_id=user.tenant_id,
        candidate_id=user.user_id if user.role == "candidate" else None, endpoint=endpoint,
        pending_reply_cutoff=pending_reply_cutoff)


def poll_not_modified(request: Request, version: str | None, session_id: UUID, user: UserContext, endpoint: str) -> Response | None:
    # A version-bound validator proves a prior successful read. '*' alone does
    # not prove report readiness or access and must take the ordinary read path.
    if version is None or "*" in request.headers.get("if-none-match", ""):
        return None
    return conditional_not_modified(request, poll_etag(version, session_id, user, endpoint))


def set_poll_etag(response: Response, version: str | None, session_id: UUID, user: UserContext, endpoint: str) -> None:
    # The body is read after this fingerprint; later writes change the
    # fingerprint and make the next conditional poll return a full response.
    etag = f'"{uuid4()}"'
    if version is not None:
        etag = poll_etag(version, session_id, user, endpoint)
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = "private, no-cache"
