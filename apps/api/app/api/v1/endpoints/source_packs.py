from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from app.content.deck_html_rules import DeckHTMLValidationError
from app.content.output_html_rules import OutputHTMLValidationError
from app.content.material_retirement import refuse_retired_materials
from app.core.deck_html import canonicalize_artifact_content
from app.core.output_html import canonicalize_output
from app.api.deps import require_roles
from app.core.security import UserContext
from app.schemas.source_packs import (
    MockSourcePackCreateRequest,
    SourcePack,
    SourcePackApproveRequest,
    SourcePackCreate,
    SourcePackUpdate,
)
from app.repositories.audit import audit
from app.repositories.runtime import case_repository, source_pack_repository
from app.services.family_content_checks import source_pack_approval_failure
from app.services.scenario_bundle_rules import reject_bundle_managed
from app.services.source_packs import SourcePackGateError, build_mock_source_pack

router = APIRouter(prefix="/v1/source-packs", tags=["source-packs"])


def _canonicalize_deck_materials(pack: SourcePack) -> None:
    """Decks and outputs store canonical HTML; sources stay as authored (pack validation checks them)."""
    try:
        refuse_retired_materials(pack.materials, "materials")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    for material in pack.materials:
        try:
            material.content = canonicalize_artifact_content(material.content, material.metadata)
            if material.metadata.get("content_mode") == "output_html_v1":
                material.content = canonicalize_output(material.content).decode("utf-8")
        except DeckHTMLValidationError as exc:
            raise HTTPException(status_code=400, detail=f"deck_html_invalid:{exc.rule}:{material.id}") from exc
        except OutputHTMLValidationError as exc:
            raise HTTPException(status_code=400, detail=f"output_html_invalid:{exc.rule}:{material.id}") from exc


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _pack_for_tenant(pack_id: UUID, tenant_id: str) -> SourcePack:
    existing = source_pack_repository.get_pack(pack_id)
    if existing is None or existing.tenant_id != tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source pack not found")
    return existing


def _reject_published_family_pack_mutation(pack_id: UUID, tenant_id: str) -> None:
    for family in case_repository.list_task_families(tenant_id):
        uses_pack = any(
            attempt.source_pack_id == pack_id
            for attempt in family.flow_config.attempts
        )
        if uses_pack:
            reject_bundle_managed(family.generation_diagnostics, tenant_id)
        if family.status != "published":
            continue
        if uses_pack:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Source pack belongs to a published task family; use the "
                    "published-family sync path"
                ),
            )


@router.post("", response_model=SourcePack, status_code=status.HTTP_201_CREATED)
def create_source_pack(
    payload: SourcePackCreate,
    user: UserContext = Depends(require_roles("admin")),
) -> SourcePack:
    pack = SourcePack(tenant_id=user.tenant_id, **payload.model_dump())
    _canonicalize_deck_materials(pack)
    source_pack_repository.save_pack(pack)
    audit(user, "create", "source_pack", str(pack.id))
    return pack


@router.get("", response_model=dict[str, list[SourcePack]])
def list_source_packs(
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "developer")),
) -> dict[str, list[SourcePack]]:
    return {"items": source_pack_repository.list_packs(user.tenant_id)}


@router.post("/mock", response_model=SourcePack, status_code=status.HTTP_201_CREATED)
def create_mock_source_pack(
    payload: MockSourcePackCreateRequest,
    user: UserContext = Depends(require_roles("admin")),
) -> SourcePack:
    try:
        pack = build_mock_source_pack(payload, user.tenant_id)
    except SourcePackGateError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    source_pack_repository.save_pack(pack)
    audit(user, "create", "mock_source_pack", str(pack.id), {"template_id": payload.template_id})
    return pack


@router.get("/{pack_id}", response_model=SourcePack)
def get_source_pack(
    pack_id: UUID,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "developer")),
) -> SourcePack:
    return _pack_for_tenant(pack_id, user.tenant_id)


@router.patch("/{pack_id}", response_model=SourcePack)
def update_source_pack(
    pack_id: UUID,
    payload: SourcePackUpdate,
    user: UserContext = Depends(require_roles("admin")),
) -> SourcePack:
    existing = _pack_for_tenant(pack_id, user.tenant_id)
    _reject_published_family_pack_mutation(pack_id, user.tenant_id)
    if payload.status is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Source pack status transitions must use lifecycle endpoints",
        )
    if existing.status == "deprecated":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Deprecated source pack cannot be edited")

    merged = {**existing.model_dump(mode="json"), **payload.model_dump(exclude_none=True)}
    if existing.status == "approved":
        merged["status"] = "draft"
        merged["approved_by"] = None
        merged["approved_at"] = None
    merged["updated_at"] = _now()
    pack = SourcePack.model_validate(merged)
    _canonicalize_deck_materials(pack)
    source_pack_repository.save_pack(pack)
    audit(user, "update", "source_pack", str(pack_id))
    return pack


@router.post("/{pack_id}/approve", response_model=SourcePack)
def approve_source_pack(
    pack_id: UUID,
    payload: SourcePackApproveRequest | None = None,
    user: UserContext = Depends(require_roles("admin")),
) -> SourcePack:
    existing = _pack_for_tenant(pack_id, user.tenant_id)
    _reject_published_family_pack_mutation(pack_id, user.tenant_id)
    if existing.status == "deprecated":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Deprecated source pack cannot be approved")
    approval_failure = source_pack_approval_failure(existing)
    if approval_failure:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=approval_failure)

    now = _now()
    pack = existing.model_copy(
        update={
            "status": "approved",
            "review_note": payload.review_note if payload is not None else None,
            "approved_by": user.user_id,
            "approved_at": now,
            "updated_at": now,
        }
    )
    source_pack_repository.save_pack(pack)
    audit(user, "approve", "source_pack", str(pack_id), {"review_note": pack.review_note})
    return pack


@router.post("/{pack_id}/deprecate", response_model=SourcePack)
def deprecate_source_pack(
    pack_id: UUID,
    user: UserContext = Depends(require_roles("admin")),
) -> SourcePack:
    existing = _pack_for_tenant(pack_id, user.tenant_id)
    _reject_published_family_pack_mutation(pack_id, user.tenant_id)
    if existing.status == "deprecated":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Source pack is already deprecated")
    pack = existing.model_copy(update={"status": "deprecated", "updated_at": _now()})
    source_pack_repository.save_pack(pack)
    audit(user, "deprecate", "source_pack", str(pack_id))
    return pack
