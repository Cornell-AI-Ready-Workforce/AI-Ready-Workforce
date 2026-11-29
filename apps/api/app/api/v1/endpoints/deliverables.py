from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException

from app.services.candidate_session_access import require_candidate_session_mutable
from app.api.deps import require_roles
from app.core.security import UserContext
from app.schemas.workspace import (
    Deliverable,
    DeliverableListResponse,
    DeliverableSubmitRequest,
)
from app.api.v1.endpoints.session_access import get_session_for_access
from app.events import content_reference
from app.repositories.audit import audit
from app.services.deliverable_utils import render_deliverable_submission_text
from app.services.assessment_preflight import require_assessment_preflight_acknowledgement
from app.services.cowork_session import is_cowork_workspace_session
from app.repositories.runtime import session_repository
from app.repositories.store import store

router = APIRouter(prefix="/v1/sessions", tags=["deliverables"])


def _get_deliverable_or_404(deliverable_id: UUID) -> dict:
    row = store.session_deliverables.get(deliverable_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Deliverable not found")
    return row


def _raw_content_opted_in(session_payload: dict) -> bool:
    policy = session_payload.get("policy") if isinstance(session_payload.get("policy"), dict) else {}
    return bool(policy.get("raw_content_opt_in", False))


def _reject_candidate_workspace_legacy_deliverable(session_payload: dict) -> None:
    if is_cowork_workspace_session(session_payload.get("policy")):
        raise HTTPException(
            status_code=409,
            detail=(
                "Candidate Workspace deliverables are selected from workspace "
                "outputs"
            ),
        )


def _retained_deliverable_content(payload: DeliverableSubmitRequest, *, raw_content_opt_in: bool) -> dict:
    if raw_content_opt_in:
        return {
            "content_markdown": payload.content_markdown,
            "content_json": payload.content_json,
            "raw_content_retained": True,
        }
    return {
        "content_markdown": "",
        "content_json": {},
        "raw_content_retained": False,
    }


@router.post("/{session_id}/deliverables", response_model=Deliverable, status_code=201)
def create_deliverable(
    session_id: UUID,
    payload: DeliverableSubmitRequest,
    user: UserContext = Depends(require_roles("candidate")),
) -> Deliverable:
    session_payload = get_session_for_access(session_id, user)
    require_candidate_session_mutable(session_payload)
    _reject_candidate_workspace_legacy_deliverable(session_payload)
    require_assessment_preflight_acknowledgement(session_id, session_payload)
    now = datetime.now(timezone.utc)
    deliverable_id = uuid4()
    row = {
        "id": str(deliverable_id),
        "session_id": str(session_id),
        "part_id": None,
        "deliverable_type": payload.deliverable_type,
        **_retained_deliverable_content(payload, raw_content_opt_in=_raw_content_opted_in(session_payload)),
        "embedded_artifacts": payload.embedded_artifacts,
        "artifact_manifest": payload.artifact_manifest,
        "status": "draft",
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    store.session_deliverables[deliverable_id] = row
    audit(
        user,
        "create_deliverable",
        "session",
        str(session_id),
        {"deliverable_id": str(deliverable_id), "raw_content_retained": row["raw_content_retained"]},
    )
    return Deliverable.model_validate(row)


@router.get("/{session_id}/deliverables", response_model=DeliverableListResponse)
def list_deliverables(
    session_id: UUID,
    user: UserContext = Depends(require_roles("candidate", "admin", "hiring_manager", "hiring_specialist")),
) -> DeliverableListResponse:
    get_session_for_access(session_id, user)
    items = []
    for row in store.session_deliverables.values_where(session_id=str(session_id)):
        if row.get("session_id") == str(session_id):
            items.append(Deliverable.model_validate(row))
    return DeliverableListResponse(items=items)


@router.get("/{session_id}/deliverables/{deliverable_id}", response_model=Deliverable)
def get_deliverable(
    session_id: UUID,
    deliverable_id: UUID,
    user: UserContext = Depends(require_roles("candidate", "admin", "hiring_manager", "hiring_specialist")),
) -> Deliverable:
    get_session_for_access(session_id, user)
    row = _get_deliverable_or_404(deliverable_id)
    if row.get("session_id") != str(session_id):
        raise HTTPException(status_code=404, detail="Deliverable not found")
    return Deliverable.model_validate(row)


@router.put("/{session_id}/deliverables/{deliverable_id}", response_model=Deliverable)
def update_deliverable(
    session_id: UUID,
    deliverable_id: UUID,
    payload: DeliverableSubmitRequest,
    user: UserContext = Depends(require_roles("candidate")),
) -> Deliverable:
    session_payload = get_session_for_access(session_id, user)
    require_candidate_session_mutable(session_payload)
    _reject_candidate_workspace_legacy_deliverable(session_payload)
    require_assessment_preflight_acknowledgement(session_id, session_payload)
    row = _get_deliverable_or_404(deliverable_id)
    if row.get("session_id") != str(session_id):
        raise HTTPException(status_code=404, detail="Deliverable not found")
    if row.get("status") == "submitted":
        raise HTTPException(status_code=409, detail="Cannot update a submitted deliverable")

    row.update(_retained_deliverable_content(payload, raw_content_opt_in=_raw_content_opted_in(session_payload)))
    row["deliverable_type"] = payload.deliverable_type
    row["embedded_artifacts"] = payload.embedded_artifacts
    row["artifact_manifest"] = payload.artifact_manifest
    row["updated_at"] = datetime.now(timezone.utc).isoformat()
    store.session_deliverables[deliverable_id] = row
    audit(
        user,
        "update_deliverable",
        "session",
        str(session_id),
        {"deliverable_id": str(deliverable_id), "raw_content_retained": row["raw_content_retained"]},
    )
    return Deliverable.model_validate(row)


@router.post("/{session_id}/deliverables/{deliverable_id}/submit", response_model=Deliverable)
def submit_deliverable(
    session_id: UUID,
    deliverable_id: UUID,
    user: UserContext = Depends(require_roles("candidate")),
) -> Deliverable:
    session_payload = get_session_for_access(session_id, user)
    require_candidate_session_mutable(session_payload)
    _reject_candidate_workspace_legacy_deliverable(session_payload)
    require_assessment_preflight_acknowledgement(session_id, session_payload)
    row = _get_deliverable_or_404(deliverable_id)
    if row.get("session_id") != str(session_id):
        raise HTTPException(status_code=404, detail="Deliverable not found")
    if row.get("status") == "submitted":
        raise HTTPException(status_code=409, detail="Already submitted")

    row["status"] = "submitted"
    row["updated_at"] = datetime.now(timezone.utc).isoformat()
    store.session_deliverables[deliverable_id] = row
    # WS10 A2: capture the deliverable body by reference — the raw content stays
    # in the deliverables store (purgeable), never in the event payload.
    reference = content_reference(
        store="deliverables",
        key=str(deliverable_id),
        field="submission",
        body=render_deliverable_submission_text(row),
    )
    session_repository.append_events(
        session_id,
        [{"event_type": "deliverable_submitted", "payload": {"deliverable_id": str(deliverable_id), **reference}}],
        producer="deliverables",
    )
    audit(user, "submit_deliverable", "session", str(session_id), {"deliverable_id": str(deliverable_id)})
    return Deliverable.model_validate(row)
