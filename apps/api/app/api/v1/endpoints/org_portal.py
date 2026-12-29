from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response, Query, HTTPException
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy import text

from app.api.deps import require_operator_password_session
from app.core.principal_context import PlatformOperatorContext
from app.core.security import UserContext, get_platform_operator_context, get_user_context
from app.db.router import get_session_for_current_tenant
from app.db.session import SessionLocal
from app.repositories.score_run_results import AmbiguousScoreResult
from app.schemas.org_portal import (
    OrgEntryConfig,
    OrgCreateRequest,
    OrgCreateResponse,
    OrgPublicResponse,
    OrgStaffCreateRequest,
    OperatorOrgView,
    OrgStaffCreateResponse,
    OrgStaffListResponse,
    OrgStaffMember,
    OrgUpdateRequest,
    OrgUpdateResponse,
    StaffAuthResponse,
    StaffSetupCompleteRequest,
    StaffSetupContext,
    StaffSetupInspectRequest,
    StaffSetupLinkResponse,
    StaffSignInRequest,
    OrgDashboardResponse,
    EmployeeLinkContext,
    EmployeeLinkInspectRequest,
    EmployeeResetRequest,
    EmployeeResetResponse,
)
from app.schemas.common import ErrorResponse
from app.schemas.assessments import TryoutKey
from app.services import org_portal, org_staff_list, staff_auth
from app.services.employee_reset import reset_employee_task
from app.db.platform_operator_audit import append_platform_operator_audit
from app.core.staff_identity import WS23_ROLES


def no_store(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


class PortalRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request):
            try:
                return await handler(request)
            except HTTPException as exc:
                exc.headers = {**(exc.headers or {}), "Cache-Control": "private, no-store"}
                raise
            except SQLAlchemyError:
                raise HTTPException(
                    503, "Portal data store is unavailable", headers={"Cache-Control": "private, no-store"}
                ) from None

        return handle


router = APIRouter(
    tags=["org-portal"],
    route_class=PortalRoute,
    dependencies=[Depends(no_store)],
    responses={code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 410, 422, 429, 503)},
)
Operator = Annotated[PlatformOperatorContext, Depends(get_platform_operator_context)]


def password_operator(action: str):
    """An operator password session; routes that return a staff credential or preview token refuse API keys."""
    return Depends(require_operator_password_session(action=action))
OrgHost = Annotated[str | None, Header(alias="x-aiw-org-slug")]


@router.get("/v1/operator/organizations/{organization_id}/entry")
def get_org_entry(organization_id: str, operator: Operator) -> OrgEntryConfig:
    return org_portal.operator_org_entry(operator, organization_id)


@router.put("/v1/operator/organizations/{organization_id}/entry")
def replace_org_entry(organization_id: str, payload: OrgEntryConfig, operator: Operator) -> OrgEntryConfig:
    return org_portal.operator_org_entry(operator, organization_id, payload)


def portal_staff(user: Annotated[UserContext, Depends(get_user_context)]):
    with get_session_for_current_tenant() as db:
        org_portal.require_feature(db, user.organization_id, "team")
    if user.role not in WS23_ROLES:
        raise HTTPException(403, "Forbidden")
    return user


def portal_admin(user: Annotated[UserContext, Depends(portal_staff)]):
    if user.role != "org_admin":
        raise HTTPException(403, "Forbidden")
    return user


Staff = Annotated[UserContext, Depends(portal_staff)]
Admin = Annotated[UserContext, Depends(portal_admin)]


@router.post("/v1/org-portal/employee-reset")
def admin_employee_reset(payload: EmployeeResetRequest, user: Admin) -> EmployeeResetResponse:
    return reset_employee_task(user.organization_id, payload, actor_id=user.user_id, role=user.role)


@router.post("/v1/operator/organizations/{organization_id}/employee-reset")
def employee_reset(organization_id: str, payload: EmployeeResetRequest, operator: Operator) -> EmployeeResetResponse:
    with org_portal.operator_target(operator, organization_id):
        return reset_employee_task(organization_id, payload, actor_id=operator.subject, role="operator")


@router.post("/v1/employee-links/inspect")
def inspect_employee_link(
    payload: EmployeeLinkInspectRequest, request: Request, x_aiw_org_slug: OrgHost = None,
) -> EmployeeLinkContext:
    from app.services.employee_links import inspect_employee_link

    staff_auth.throttle(request, bucket="employee_link_inspect")
    return inspect_employee_link(payload.token, x_aiw_org_slug)


_DASHBOARD_INCONSISTENT = "Dashboard data is inconsistent. Retry scoring for affected sessions or contact support."


@router.get("/v1/org-portal/dashboard")
def dashboard(
    user: Annotated[UserContext, Depends(get_user_context)], range: Annotated[int, Query()] = 30, group: str | None = None
) -> OrgDashboardResponse:
    from app.services.cohort_report import CohortReportStateError
    from app.services.org_dashboard import read_dashboard

    if range not in (7, 30, 90):
        raise HTTPException(422, "Invalid dashboard range")
    if user.role not in WS23_ROLES:
        raise HTTPException(403, "Forbidden")
    try:
        with get_session_for_current_tenant() as db:
            db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            db.execute(text("SET TRANSACTION READ ONLY"))
            return read_dashboard(db, user.organization_id, range_days=range, group=group)
    except (CohortReportStateError, AmbiguousScoreResult) as exc:
        raise HTTPException(409, _DASHBOARD_INCONSISTENT) from exc


@router.get("/v1/operator/organizations/{organization_id}/portal-view/dashboard")
def view_dashboard(
    organization_id: str, operator: Operator, range: Annotated[int, Query()] = 30, group: str | None = None
) -> OrgDashboardResponse:
    from app.services.cohort_report import CohortReportStateError
    from app.services.org_dashboard import read_dashboard

    if range not in (7, 30, 90):
        raise HTTPException(422, "Invalid dashboard range")
    # Translated outside the view session so its audit row records an error.
    try:
        with org_portal.portal_view_session(operator, organization_id, "dashboard") as db:
            return read_dashboard(db, organization_id, range_days=range, group=group)
    except (CohortReportStateError, AmbiguousScoreResult) as exc:
        raise HTTPException(409, _DASHBOARD_INCONSISTENT) from exc


@router.get("/v1/org-portal/public")
def public_org(slug: str) -> OrgPublicResponse:
    with SessionLocal() as db:
        return org_portal.public_organization(org_portal.organization_by_slug(db, slug))


@router.post("/v1/operator/organizations", status_code=201)
def create_org(payload: OrgCreateRequest, operator: Operator) -> OrgCreateResponse:
    return org_portal.create_organization(payload, operator)


@router.patch("/v1/operator/organizations/{organization_id}")
def update_org(organization_id: str, payload: OrgUpdateRequest, operator: Operator) -> OrgUpdateResponse:
    return org_portal.update_organization(operator, organization_id, payload)


@router.post("/v1/staff-auth/sign-in")
def sign_in(payload: StaffSignInRequest, request: Request, x_aiw_org_slug: OrgHost = None) -> StaffAuthResponse:
    return staff_auth.sign_in(payload, x_aiw_org_slug, request)


@router.post("/v1/staff-auth/setup/inspect")
def inspect_setup(
    payload: StaffSetupInspectRequest, request: Request, x_aiw_org_slug: OrgHost = None
) -> StaffSetupContext:
    staff_auth.throttle(request, bucket="staff_setup_inspect")
    context, _ = staff_auth.inspect_setup(payload.token, x_aiw_org_slug)
    return context


@router.post("/v1/staff-auth/setup/complete")
def complete_setup(
    payload: StaffSetupCompleteRequest, request: Request, x_aiw_org_slug: OrgHost = None
) -> StaffAuthResponse:
    return staff_auth.complete_setup(payload, x_aiw_org_slug, request)


@router.get("/v1/org-portal/staff")
def staff_list(user: Staff) -> OrgStaffListResponse:
    identities = org_staff_list.staff_identities(user.organization_id)
    with get_session_for_current_tenant() as db:
        return org_staff_list.list_staff(db, user.organization_id, identities=identities)


@router.post("/v1/org-portal/staff", status_code=201)
def staff_add(payload: OrgStaffCreateRequest, user: Admin) -> OrgStaffCreateResponse:
    return org_portal.add_staff(user.organization_id, payload, user)


@router.post("/v1/org-portal/staff/{membership_id}/setup-link")
def staff_link(membership_id: str, user: Admin) -> StaffSetupLinkResponse:
    return org_portal.new_setup_link(user.organization_id, membership_id, user)


@router.post("/v1/org-portal/staff/{membership_id}/disable")
def staff_disable(membership_id: str, user: Admin) -> OrgStaffMember:
    return org_portal.disable_staff(user.organization_id, membership_id, user)


@router.get("/v1/operator/organizations/{organization_id}/staff")
def operator_staff_list(organization_id: str, operator: Operator) -> OrgStaffListResponse:
    identities = org_staff_list.staff_identities(organization_id)
    with org_portal.operator_target(operator, organization_id), get_session_for_current_tenant() as db:
        result = org_staff_list.list_staff(db, organization_id, identities=identities)
    append_platform_operator_audit(
        actor_subject=operator.subject,
        action="organization_staff_read",
        outcome="success",
        target_tenant_id=organization_id,
    )
    return result


@router.post("/v1/operator/organizations/{organization_id}/staff", status_code=201)
def operator_staff_add(
    organization_id: str,
    payload: OrgStaffCreateRequest,
    operator: Annotated[PlatformOperatorContext, password_operator("operator_staff_add")],
) -> OrgStaffCreateResponse:
    with org_portal.operator_target(operator, organization_id):
        return org_portal.add_staff(organization_id, payload, operator)


@router.post("/v1/operator/organizations/{organization_id}/staff/{membership_id}/setup-link")
def operator_staff_link(
    organization_id: str,
    membership_id: str,
    operator: Annotated[PlatformOperatorContext, password_operator("operator_staff_setup_link")],
) -> StaffSetupLinkResponse:
    with org_portal.operator_target(operator, organization_id):
        return org_portal.new_setup_link(organization_id, membership_id, operator)


@router.post("/v1/operator/organizations/{organization_id}/staff/{membership_id}/disable")
def operator_staff_disable(organization_id: str, membership_id: str, operator: Operator) -> OrgStaffMember:
    with org_portal.operator_target(operator, organization_id):
        return org_portal.disable_staff(organization_id, membership_id, operator)


@router.post("/v1/operator/organizations/{organization_id}/portal-view")
def enter_portal(organization_id: str, operator: Operator) -> OperatorOrgView:
    with SessionLocal() as registry_db:
        org = org_portal.registered_organization(registry_db, organization_id)
    with org_portal.operator_target(operator, organization_id), get_session_for_current_tenant() as db:
        config = org_portal.active_config(db, organization_id)
        result = OperatorOrgView(
            organization_id=organization_id,
            organization=org_portal.public_organization(org),
            portal_features=config.portal_features,
        )
    append_platform_operator_audit(
        actor_subject=operator.subject,
        action="portal_view_enter",
        outcome="success",
        target_tenant_id=organization_id,
    )
    return result


@router.delete("/v1/operator/organizations/{organization_id}/portal-view", status_code=204)
def exit_portal(organization_id: str, operator: Operator) -> None:
    with org_portal.operator_target(operator, organization_id), SessionLocal.begin() as db:
        org_portal.append_operator_audit_in_session(
            db,
            actor_subject=operator.subject,
            action="portal_view_exit",
            outcome="success",
            target_tenant_id=organization_id,
        )


@router.get("/v1/operator/organizations/{organization_id}/portal-view/staff")
def view_staff(organization_id: str, operator: Operator) -> OrgStaffListResponse:
    identities = org_staff_list.staff_identities(organization_id)
    with org_portal.portal_view_session(operator, organization_id, "team") as db:
        return org_staff_list.list_staff(db, organization_id, identities=identities)


@router.api_route(
    "/v1/operator/organizations/{organization_id}/portal-view/staff",
    methods=["POST", "PUT", "PATCH", "DELETE"],
    include_in_schema=False,
)
@router.api_route(
    "/v1/operator/organizations/{organization_id}/portal-view/dashboard",
    methods=["POST", "PUT", "PATCH", "DELETE"],
    include_in_schema=False,
)
def deny_view_write(organization_id: str, operator: Operator):
    append_platform_operator_audit(
        actor_subject=operator.subject,
        action="portal_view_write_denied",
        outcome="denied",
        target_tenant_id=organization_id,
    )
    raise HTTPException(405, "Operator portal view is read only")


# Catalog writes are exposed for the operator provisioning scripts, without a UI.
from uuid import UUID
from app.schemas.scenarios import (ScenarioRegistrationRequest, ScenarioRead, ScenarioListResponse,
    ScenarioAssignRequest, AssignedScenario, AssignedScenarioListResponse, ScenarioAdoptRequest, ScenarioAdoptResponse,
    TryoutSetRequest, TryoutResponse)
from app.services import scenarios


@router.get("/v1/operator/tryout/entries")
def list_tryouts(operator: Operator) -> list[TryoutResponse]:
    from app.services.tryout import list_tryouts
    return list_tryouts(operator)


@router.delete("/v1/operator/tryout/entries/{key}")
def remove_tryout(key: TryoutKey, operator: Operator, dry_run: bool = False) -> TryoutResponse:
    from app.services.tryout import remove_tryout
    return remove_tryout(operator, key, dry_run=dry_run)


@router.get('/v1/operator/tryout')
def show_tryout(operator: Operator) -> TryoutResponse:
    from app.services.tryout import show_tryout
    return show_tryout(operator)


@router.post('/v1/operator/tryout')
def set_tryout(payload: TryoutSetRequest, operator: Operator) -> TryoutResponse:
    from app.services.tryout import set_tryout
    return set_tryout(operator, payload.scenario_id, payload.feedback_condition, dry_run=payload.dry_run, key=payload.key)

IdempotencyKey = Annotated[str, Header(alias='Idempotency-Key', min_length=1, max_length=128)]


@router.post('/v1/operator/scenario-library')
def create_scenario_library(operator: Operator) -> dict[str, str]:
    return scenarios.create_library(operator)


@router.put('/v1/operator/scenarios/{scenario_id}/registration')
def register_scenario(scenario_id: UUID, payload: ScenarioRegistrationRequest, operator: Operator) -> ScenarioRead:
    return scenarios.register_scenario(scenario_id, payload, operator)


@router.get('/v1/operator/scenarios')
def scenario_library(operator: Operator) -> ScenarioListResponse:
    return scenarios.list_scenarios(operator)


@router.get('/v1/operator/scenarios/{scenario_id}')
def scenario_detail(scenario_id: UUID, operator: Operator) -> ScenarioRead:
    return scenarios.read_scenario(operator, str(scenario_id))


@router.get('/v1/operator/organizations/{organization_id}/scenario-options')
def scenario_options(organization_id: str, operator: Operator) -> ScenarioListResponse:
    return scenarios.list_scenarios(operator, organization_id=organization_id)


@router.get('/v1/operator/organizations/{organization_id}/scenarios')
def assigned_scenarios(organization_id: str, operator: Operator) -> AssignedScenarioListResponse:
    with org_portal.operator_target(operator, organization_id), get_session_for_current_tenant() as db:
        return scenarios.list_assignments(db, organization_id)


@router.post('/v1/operator/organizations/{organization_id}/scenarios', status_code=201)
def assign_scenario(organization_id: str, payload: ScenarioAssignRequest, operator: Operator,
                    idempotency_key: IdempotencyKey) -> AssignedScenario:
    return scenarios.assign_scenario(operator, organization_id, payload.scenario_id, idempotency_key,
                                     (payload.condition_assignment, payload.feedback_condition), mode=payload.mode)


@router.delete('/v1/operator/organizations/{organization_id}/scenarios/{scenario_id}')
def remove_scenario(organization_id: str, scenario_id: UUID, operator: Operator,
                    assignment_id: UUID | None = None) -> AssignedScenario:
    return scenarios.remove_scenario(operator, organization_id, scenario_id, assignment_id)


@router.post('/v1/operator/organizations/{organization_id}/scenarios/{scenario_id}/adopt')
def adopt_scenario(organization_id: str, scenario_id: UUID, payload: ScenarioAdoptRequest,
                   operator: Operator) -> ScenarioAdoptResponse:
    from app.services.scenario_adopt import adopt_scenario

    return adopt_scenario(operator, organization_id, scenario_id, payload)


from fastapi import File, Form, UploadFile
from app.schemas.scenarios import EmployeeUploadBatch, EmployeeUploadListResponse
from app.services import employee_links


@router.post('/v1/operator/organizations/{organization_id}/employee-uploads', status_code=201)
async def employee_upload(organization_id: str, operator: Operator, idempotency_key: IdempotencyKey,
                          scenario_id: Annotated[UUID, Form()], file: Annotated[UploadFile, File()]) -> EmployeeUploadBatch:
    from starlette.concurrency import run_in_threadpool

    try:
        content = await file.read(employee_links.MAX_CSV_BYTES + 1)
        return await run_in_threadpool(employee_links.upload_employees, operator, organization_id,
            scenario_id=scenario_id, file_name=file.filename or '', content=content, idempotency_key=idempotency_key)
    finally:
        await file.close()


@router.get('/v1/operator/organizations/{organization_id}/employee-uploads')
def employee_uploads(organization_id: str, operator: Operator) -> EmployeeUploadListResponse:
    with org_portal.operator_target(operator, organization_id), get_session_for_current_tenant() as db:
        return employee_links.list_uploads(db, organization_id)


@router.get('/v1/operator/organizations/{organization_id}/employee-uploads/{batch_id}/links.csv',
            response_class=Response, responses={200: {'content': {'text/csv': {}}}})
def employee_upload_links(organization_id: str, batch_id: UUID, operator: Operator) -> Response:
    with org_portal.operator_target(operator, organization_id), org_portal.shared_portal_session(organization_id, write=True) as db:
        content = employee_links.download_links(db, organization_id, batch_id)
        from app.repositories.store import store
        from app.db.platform_operator_audit import append_operator_audit_in_session
        store.audit_logs.append_in_session(db, {'tenant_id': organization_id, 'actor_role': 'operator',
            'action': 'employee_links_download', 'resource_type': 'employee_upload_batch', 'resource_id': str(batch_id), 'metadata': {}})
        append_operator_audit_in_session(db, actor_subject=operator.subject, action='employee_links_download', outcome='success', target_tenant_id=organization_id)
    return Response(content, media_type='text/csv', headers={
        'Cache-Control': 'private, no-store', 'Content-Disposition': 'attachment; filename="links.csv"'})
