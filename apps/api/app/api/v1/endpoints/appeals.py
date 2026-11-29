"""Appeal-request endpoints — AEDT skeleton for "right to contest."

Surface area is intentionally minimal:

- ``POST /v1/appeals`` — a candidate files an appeal against one of their
  own scored sessions. Status starts at ``submitted``.
- ``GET /v1/appeals`` — admins/reviewers see every appeal in their tenant;
  candidates see only their own.
- ``GET /v1/appeals/{appeal_id}`` — single-record fetch with the same
  visibility rule as the list endpoint.
- ``PATCH /v1/appeals/{appeal_id}`` — admin/reviewer transitions the
  status (submitted → under_review → resolved | withdrawn) and records a
  resolution note. ``resolved_by`` and ``resolved_at`` stamp on the
  terminal transitions automatically.

The state machine is enforced server-side: candidates cannot edit appeals
once filed, and reviewers cannot reopen a resolved appeal.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status

from app.services.candidate_session_access import require_candidate_session_accessible
from app.api.deps import require_roles
from app.core.security import UserContext
from app.schemas.contracts import (
    AppealCreateRequest,
    AppealListResponse,
    AppealRequest,
    AppealUpdateRequest,
    ReviewQueueItem,
)
from app.repositories.audit import audit
from app.repositories.runtime import scoring_repository, session_repository
from app.repositories.session_reads import frozen_snapshot_protocol, refuse_retired_frozen_protocol
from app.repositories.store import store


router = APIRouter(prefix="/v1/appeals", tags=["appeals"])


_TERMINAL_STATUSES: set[str] = {"resolved", "withdrawn"}
_REVIEWER_ROLES: tuple[str, ...] = ("admin", "hiring_manager", "hiring_specialist")
_ALL_ROLES: tuple[str, ...] = (*_REVIEWER_ROLES, "candidate")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _is_reviewer(user: UserContext) -> bool:
    return user.role in _REVIEWER_ROLES


def _open_remediation_review(appeal: AppealRequest, user: UserContext, now: datetime) -> None:
    """Audit #26 — an appeal taken up for review must trigger a real
    remediation action, not just a status string. Open (or re-open) the
    contested session's human-review-queue entry so a person re-examines the
    score, and persist the appeal -> session -> review linkage.

    ``review_queue`` is keyed by session, so an existing entry (e.g. one the
    scorer flagged) is re-opened with the appeal tag appended to its reason
    rather than clobbered.
    """
    appeal_tag = f"appeal_contest:{appeal.id}"
    existing = scoring_repository.get_review_item(appeal.session_id)
    if existing and existing.reason:
        reason = existing.reason if appeal_tag in existing.reason else f"{existing.reason}; {appeal_tag}"
    else:
        reason = appeal_tag
    review = ReviewQueueItem(
        session_id=appeal.session_id,
        tenant_id=appeal.tenant_id,
        status="open",
        reason=reason,
        created_by=existing.created_by if existing else user.user_id,
        created_at=existing.created_at if existing else now,
        updated_at=now,
    )
    scoring_repository.save_review_item(review)
    audit(
        user,
        "remediate",
        "appeal_request",
        str(appeal.id),
        {"session_id": str(appeal.session_id), "review_status": "open"},
    )


def _load_for_visibility(appeal_id: UUID, user: UserContext) -> AppealRequest:
    payload = store.appeal_requests.get(appeal_id)
    if payload is None or payload.get("tenant_id") != user.tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Appeal not found")
    record = AppealRequest.model_validate(payload)
    if not _is_reviewer(user) and record.candidate_id != user.user_id:
        # Candidates can only see their own appeals; mask others as 404.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Appeal not found")
    return record


@router.post("", response_model=AppealRequest, status_code=status.HTTP_201_CREATED)
def create_appeal(
    payload: AppealCreateRequest,
    user: UserContext = Depends(require_roles("candidate")),
) -> AppealRequest:
    session = session_repository.get_session(payload.session_id)
    if session is None or session.tenant_id != user.tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    if session.candidate_id != user.user_id:
        # Mask cross-candidate appeal attempts as 404 to avoid leaking session
        # ownership information across candidates within a tenant.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    require_candidate_session_accessible(session)
    # Item 41 (D1): a session frozen on a retired protocol takes no appeal.
    refuse_retired_frozen_protocol(frozen_snapshot_protocol(session.instrument_snapshot))

    now = _now()
    record = AppealRequest(
        id=uuid4(),
        tenant_id=user.tenant_id,
        session_id=payload.session_id,
        candidate_id=user.user_id,
        reason=payload.reason,
        status="submitted",
        created_at=now,
        updated_at=now,
    )
    store.appeal_requests[record.id] = record.model_dump(mode="json")
    audit(
        user,
        "create",
        "appeal_request",
        str(record.id),
        {"session_id": str(payload.session_id)},
    )
    return record


@router.get("", response_model=AppealListResponse)
def list_appeals(
    user: UserContext = Depends(require_roles(*_ALL_ROLES)),
) -> AppealListResponse:
    items: list[AppealRequest] = []
    filters = {"tenant_id": user.tenant_id}
    if not _is_reviewer(user):
        filters["candidate_id"] = user.user_id
    for payload in store.appeal_requests.values_where(**filters):
        if payload.get("tenant_id") != user.tenant_id:
            continue
        record = AppealRequest.model_validate(payload)
        if not _is_reviewer(user) and record.candidate_id != user.user_id:
            continue
        items.append(record)
    items.sort(key=lambda item: item.created_at, reverse=True)
    return AppealListResponse(items=items)


@router.get("/{appeal_id}", response_model=AppealRequest)
def get_appeal(
    appeal_id: UUID,
    user: UserContext = Depends(require_roles(*_ALL_ROLES)),
) -> AppealRequest:
    return _load_for_visibility(appeal_id, user)


@router.patch("/{appeal_id}", response_model=AppealRequest)
def update_appeal(
    appeal_id: UUID,
    payload: AppealUpdateRequest,
    user: UserContext = Depends(require_roles(*_REVIEWER_ROLES)),
) -> AppealRequest:
    record = _load_for_visibility(appeal_id, user)

    # Once an appeal reaches a terminal status the audit trail is frozen —
    # reviewers must file a new appeal rather than reopening a closed one.
    if record.status in _TERMINAL_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Appeal already resolved",
        )

    new_status = payload.status or record.status
    if new_status not in {"submitted", "under_review", "resolved", "withdrawn"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid appeal status",
        )

    now = _now()
    entering_review = new_status == "under_review" and record.status != "under_review"
    updated = record.model_copy(
        update={
            "status": new_status,
            "resolution_note": payload.resolution_note
            if payload.resolution_note is not None
            else record.resolution_note,
            "resolved_by": user.user_id if new_status in _TERMINAL_STATUSES else record.resolved_by,
            "resolved_at": now if new_status in _TERMINAL_STATUSES else record.resolved_at,
            "updated_at": now,
        }
    )
    store.appeal_requests[appeal_id] = updated.model_dump(mode="json")
    audit(
        user,
        "update",
        "appeal_request",
        str(appeal_id),
        {"status": new_status},
    )
    if entering_review:
        _open_remediation_review(updated, user, now)
    return updated
