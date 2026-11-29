from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Header, HTTPException, status

from app.api.deps import RequestContext, require_roles, request_context
from app.core.security import UserContext
from app.schemas.cases import CaseCreate, CaseGenerateRequest, CaseSpec, CaseUpdate
from app.schemas.jobs import JobAccepted
from app.services import demo_fixtures
from app.repositories.audit import audit
from app.services.jobs import submit_job
from app.repositories.runtime import case_repository
from app.services.case_blueprints import hydrate_case_blueprint, validate_case_blueprint
from app.services.scenario_bundle_rules import reject_bundle_managed_case
from app.services.simulation_runtime import known_assessment_template_ids
from app.services.source_packs import (
    SourcePackGateError,
    require_source_pack_for_fixture_generation,
    require_source_pack_for_generation,
)

router = APIRouter(prefix="/v1/cases", tags=["cases"])


AdminUser = Annotated[UserContext, Depends(require_roles("admin"))]
StaffReader = Annotated[UserContext, Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "developer"))]


def _get_case_for_tenant(case_id: UUID, tenant_id: str) -> CaseSpec:
    existing = case_repository.get_case(case_id)
    if existing is None or existing.tenant_id != tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found")
    return hydrate_case_blueprint(existing)


@router.post("", response_model=CaseSpec, status_code=status.HTTP_201_CREATED)
def create_case(
    payload: CaseCreate,
    user: AdminUser,
) -> CaseSpec:
    case = CaseSpec(tenant_id=user.tenant_id, **payload.model_dump())
    case = hydrate_case_blueprint(case, validated=None)
    case_repository.save_case(case)
    audit(user, "create", "case", str(case.id))
    return case


@router.get("", response_model=dict[str, list[CaseSpec]])
def list_cases(
    user: StaffReader,
) -> dict[str, list[CaseSpec]]:
    items = [hydrate_case_blueprint(item) for item in case_repository.list_cases(user.tenant_id)]
    return {"items": items}


@router.get("/{case_id}", response_model=CaseSpec)
def get_case(
    case_id: UUID,
    user: StaffReader,
) -> CaseSpec:
    return _get_case_for_tenant(case_id, user.tenant_id)


@router.patch("/{case_id}", response_model=CaseSpec)
def update_case(
    case_id: UUID,
    payload: CaseUpdate,
    user: AdminUser,
) -> CaseSpec:
    existing = _get_case_for_tenant(case_id, user.tenant_id).model_dump(mode="json")
    reject_bundle_managed_case(user.tenant_id, case_id=case_id)
    merged = {**existing, **payload.model_dump(exclude_none=True)}
    case = hydrate_case_blueprint(CaseSpec.model_validate(merged), validated=False)
    case_repository.save_case(case)
    audit(user, "update", "case", str(case_id))
    return case


@router.post("/{case_id}/validate", response_model=CaseSpec)
def validate_case(
    case_id: UUID,
    user: AdminUser,
) -> CaseSpec:
    existing = _get_case_for_tenant(case_id, user.tenant_id)
    reject_bundle_managed_case(user.tenant_id, case_id=case_id)
    try:
        case = validate_case_blueprint(existing)
    except ValueError as exc:
        draft_case = hydrate_case_blueprint(existing, validated=False)
        case_repository.save_case(draft_case)
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Case blueprint validation failed: {exc}") from exc
    case_repository.save_case(case)
    audit(user, "validate", "case", str(case_id))
    return case


@router.post("/{case_id}/generate", response_model=JobAccepted, status_code=status.HTTP_202_ACCEPTED)
def generate_case(
    case_id: UUID,
    user: AdminUser,
    payload: CaseGenerateRequest | None = Body(default=None),
    context: RequestContext = Depends(request_context),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JobAccepted:
    if idempotency_key is None or not idempotency_key.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing Idempotency-Key header")

    case = _get_case_for_tenant(case_id, user.tenant_id)
    if case.blueprint_validation.status != "validated":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Case blueprint must be validated before generate")
    request_payload = payload or CaseGenerateRequest()
    if request_payload.template_id is not None and request_payload.template_id not in known_assessment_template_ids():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
            detail=f"assessment_template_not_found:{request_payload.template_id}")
    if request_payload.mode == "fixture":
        if request_payload.template_id not in demo_fixtures._FIXTURE_PROFILES:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                detail=f"fixture_template_not_found:{request_payload.template_id}")
        try:
            require_source_pack_for_fixture_generation(
                case,
                user.tenant_id,
                template_id=request_payload.template_id,
            )
        except SourcePackGateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    else:
        try:
            require_source_pack_for_generation(case, user.tenant_id)
        except SourcePackGateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    accepted = submit_job(
        job_type="generate",
        target_type="case",
        target_id=case.id,
        user=user,
        request_payload={
            "case_id": str(case.id),
            "source_pack_id": str(case.source_pack_id) if case.source_pack_id is not None else None,
            "mode": request_payload.mode,
            "template_id": request_payload.template_id,
            "variant_count": request_payload.variant_count,
            "model_override": request_payload.model_override,
            "reasoning_effort": request_payload.reasoning_effort,
            "thinking_budget_tokens": request_payload.thinking_budget_tokens,
            "request_id": context.request_id,
        },
        idempotency_key=idempotency_key,
    )
    audit(user, "submit_job", "case_generate", str(case.id), {"job_id": str(accepted.job_id)})
    return accepted
