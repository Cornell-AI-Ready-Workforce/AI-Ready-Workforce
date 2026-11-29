"""Operator-only authored import/publication, scoped to the registered library."""
from contextlib import contextmanager
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from app.api.v1.endpoints import business_context, jobs, source_packs, task_families
from app.api.v1.endpoints.assessment_runs import authenticated_launch
from app.api.v1.endpoints.org_portal import Operator, PortalRoute, no_store, password_operator
from app.core.principal_context import PlatformOperatorContext
from app.core.security import UserContext
from app.db.session import SessionLocal
from app.schemas.assessments import (
    AuthenticatedAssessmentLaunchResponse,
)
from app.schemas.intake import (
    BusinessContextPack,
    BusinessContextPackCreate,
    IntakeDraftTaskFamilyRequest,
)
from app.schemas.jobs import (
    JobAccepted,
    JobStatus,
    JobResultResponse,
)
from app.schemas.source_packs import (
    SourcePack,
    SourcePackUpdate,
    SourcePackApproveRequest,
)
from app.schemas.task_families import (
    TaskFamily,
    TaskFamilyReviewRequest,
    TaskFamilyPublishRequest,
    DataPackValidationReport,
)
from app.services.org_portal import operator_target
from app.db.platform_operator_audit import append_platform_operator_audit
from app.schemas.scenarios import ScenarioRead
from app.services import scenarios
from app.services.scenarios import library_organization

router = APIRouter(prefix='/v1/operator/scenario-library', tags=['scenario-library'], route_class=PortalRoute, dependencies=[Depends(no_store)])


@contextmanager
def library_author(operator, action):
    tenant_id = None
    try:
        with SessionLocal() as db:
            library = library_organization(db)
            tenant_id, slug = library.id, library.slug
        # Only this server-selected library may use the existing authoring functions.
        # No staff credential or arbitrary-tenant delegation is minted.
        with operator_target(operator, tenant_id):
            yield UserContext(role='admin', user_id=operator.subject, organization_id=tenant_id, org_slug=slug)
    except Exception as exc:
        append_platform_operator_audit(actor_subject=operator.subject, action=action, outcome='denied' if isinstance(exc, HTTPException) and exc.status_code < 500 else 'error', target_tenant_id=tenant_id)
        raise
    else:
        append_platform_operator_audit(actor_subject=operator.subject, action=action, outcome='success', target_tenant_id=tenant_id)


@router.post('/business-context/packs', status_code=201)
def create_pack(payload: BusinessContextPackCreate, operator: Operator) -> BusinessContextPack:
    with library_author(operator, 'scenario_library_context_create') as user:
        return business_context.create_pack(payload, user=user)


@router.post('/business-context/packs/{pack_id}/draft-task-family', status_code=202)
def import_family(pack_id: UUID, payload: IntakeDraftTaskFamilyRequest, operator: Operator,
                  idempotency_key: str | None = Header(default=None, alias='Idempotency-Key')) -> JobAccepted:
    if payload.generation_mode != 'authored':
        raise HTTPException(422, 'Scenario library import requires authored content')
    with library_author(operator, 'scenario_library_import') as user:
        return business_context.draft_task_family_from_pack(pack_id, payload, user=user, idempotency_key=idempotency_key)


@router.get('/jobs/{job_id}')
def get_job(job_id: UUID, operator: Operator) -> JobStatus:
    with library_author(operator, 'scenario_library_job_read') as user:
        return jobs.get_job(job_id, user=user)


@router.get('/jobs/{job_id}/result')
def get_job_result(job_id: UUID, operator: Operator) -> JobResultResponse:
    with library_author(operator, 'scenario_library_job_result') as user:
        return jobs.get_job_result_payload(job_id, user=user)


@router.get('/task-families/{family_id}')
def get_family(family_id: UUID, operator: Operator) -> TaskFamily:
    with library_author(operator, 'scenario_library_family_read') as user:
        return task_families.get_task_family(family_id, user=user)


@router.post('/task-families/{family_id}/data-pack/validate')
def validate_family(family_id: UUID, operator: Operator) -> DataPackValidationReport:
    with library_author(operator, 'scenario_library_validate') as user:
        return task_families.validate_task_family_data_pack(family_id, user=user)


@router.patch('/source-packs/{pack_id}')
def update_pack(pack_id: UUID, payload: SourcePackUpdate, operator: Operator) -> SourcePack:
    with library_author(operator, 'scenario_library_materials_update') as user:
        return source_packs.update_source_pack(pack_id, payload, user=user)


@router.post('/source-packs/{pack_id}/approve')
def approve_pack(pack_id: UUID, payload: SourcePackApproveRequest, operator: Operator) -> SourcePack:
    with library_author(operator, 'scenario_library_materials_approve') as user:
        return source_packs.approve_source_pack(pack_id, payload, user=user)


@router.post('/task-families/{family_id}/review')
def review_family(family_id: UUID, payload: TaskFamilyReviewRequest, operator: Operator) -> TaskFamily:
    with library_author(operator, 'scenario_library_review') as user:
        return task_families.review_task_family(family_id, payload, user=user)


@router.post('/task-families/{family_id}/publish')
def publish_family(family_id: UUID, payload: TaskFamilyPublishRequest, operator: Operator) -> TaskFamily:
    with library_author(operator, 'scenario_library_publish') as user:
        return task_families.publish_task_family(family_id, payload, user=user)


@router.post('/task-families/{family_id}/preview-session', status_code=201)
def preview_family(family_id: UUID, operator: Annotated[PlatformOperatorContext, password_operator('scenario_library_preview')],
                   request: Request) -> AuthenticatedAssessmentLaunchResponse:
    # The staff preview, run in the library; the candidate token lets the operator's browser open it.
    with library_author(operator, 'scenario_library_preview') as user:
        return authenticated_launch(task_families.preview_task_family(family_id, user=user), request)


@router.post('/task-families/{family_id}/retire')
def retire_family(family_id: UUID, operator: Operator) -> ScenarioRead:
    # Retire is the library's only lifecycle move: published -> archived, in one step.
    with library_author(operator, 'scenario_library_retire'):
        return scenarios.retire_scenario(operator, family_id)
