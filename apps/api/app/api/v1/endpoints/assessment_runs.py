from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.services.candidate_session_access import require_candidate_session_accessible
from app.api.deps import require_roles
from app.api.research_export_response import download_research_export
from app.api.post_submit_poll import poll_not_modified, read_poll_version, set_poll_etag
from app.core.config import get_settings
from app.core.principal_context import PrincipalContext, with_principal
from app.core.rate_limit import (
    EMAIL_SEND_RATE_LIMIT,
    RATE_LIMIT_WINDOW_SECONDS,
    assessment_public_rate_limit,
    client_ip,
    rate_limit,
)
from app.core.request_context import get_request_id
from app.core.security import CANDIDATE_ROLE, UserContext, issue_access_token
from app.schemas.contracts import (
    AssessmentDebrief,
    AssessmentRun,
    AssessmentRunCreateRequest,
    AssessmentRunDashboard,
    AssessmentRunListResponse,
    AssessmentRunUpdateRequest,
    FeedbackReactionRequest,
    FeedbackReactionResponse,
    SelfAssessmentRequest,
    SelfAssessmentStatus,
    SelfReflectionRequest,
    SelfReflectionStatus,
)
from app.schemas.assessments import (
    AssessmentInviteBatchResponse,
    AssessmentLaunchRequest,
    AssessmentLaunchResponse,
    AuthenticatedAssessmentLaunchResponse,
    AssessmentParticipant,
    AssessmentParticipantCreateRequest,
    AssessmentParticipantRevokeRequest,
    AssessmentRunScoreRetryResponse,
    OpenEntryRequest,
    StudyEntryRequest,
    StudyEntryResponse,
)
from app.schemas.email import (
    EmailDelivery,
    EmailOperatorErrorResponse,
)
from app.repositories.audit import audit
from app.services.assessment_invites import (
    InviteDeliveryConfigError,
    email_provider_audit_label,
)
from app.services.email_operator_errors import (
    log_email_delivery_configuration_failure,
    log_email_delivery_failure_audit_failure,
    log_email_delivery_success_audit_failure,
    log_email_message_render_failure,
    public_email_delivery_error,
    public_email_message_render_error,
)
from app.services.email_templates import EmailTemplateError
from app.repositories.store import store
from app.core.assessment_runs_common import (
    ASSESSMENT_AUTOREVOKE_ACTOR_ID,
)
from app.services.assessment_runs_lifecycle import (
    create_assessment_participant,
    create_assessment_run,
    launch_assessment_session,
    list_assessment_runs,
    regenerate_assessment_link,
    update_assessment_run,
)
from app.services.assessment_runs_entry import (
    enter_open_participant,
    enter_study_participant,
)
from app.services.assessment_runs import (
    get_assessment_dashboard,
    get_assessment_debrief,
    get_self_assessment_status,
    record_self_assessment,
    get_self_reflection_status,
    assessment_run_export_csv,
    record_feedback_reaction,
    record_self_reflection,
    retry_failed_assessment_score_jobs,
    revoke_assessment_participant,
)
from app.services.assessment_runs_invites import (
    send_assessment_invite,
    send_assessment_run_invites,
)
from app.services.cohort_exports import (
    CohortExportNotFoundError,
    CohortExportUnavailableError,
    assessment_run_event_export_csv,
)
from app.services.cohort_report import (
    CohortReportStateError,
    CohortReportUnavailableError,
)
from app.repositories.session_reads import get_session_access
from app.repositories.organization_lookup import slug_for_organization_id
from app.services.research_export_jobs import (
    ResearchExportAccepted,
    ResearchExportJobStatus,
    ResearchExportKind,
    research_export_job_status,
    submit_research_export,
)
from app.services.session_timebox import freeze_expired_session_if_due

router = APIRouter(tags=["assessment_runs"])

_RESEARCH_EXPORT_RESPONSES = {
    status.HTTP_200_OK: {
        "description": "Checksummed research export ZIP",
        "content": {
            "application/zip": {
                "schema": {"type": "string", "format": "binary"},
            }
        },
        "headers": {
            "X-Export-Sha256": {
                "description": "Lowercase hexadecimal SHA-256 of the ZIP body",
                "schema": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
            }
        },
    },
    status.HTTP_404_NOT_FOUND: {"description": "Assessment run not found"},
    status.HTTP_409_CONFLICT: {
        "description": "research_export_not_ready"
    },
    status.HTTP_410_GONE: {"description": "research_export_expired"},
    status.HTTP_503_SERVICE_UNAVAILABLE: {
        "description": "research_export_storage_unavailable"
    },
}


@router.get("/v1/assessment-runs", response_model=AssessmentRunListResponse)
def get_runs(
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> AssessmentRunListResponse:
    items = list_assessment_runs(tenant_id=user.tenant_id)
    audit(user, "read", "assessment_run_list", user.tenant_id, {"count": len(items)})
    return AssessmentRunListResponse(items=items)


@router.post("/v1/assessment-runs", response_model=AssessmentRun, status_code=status.HTTP_201_CREATED)
def post_run(
    payload: AssessmentRunCreateRequest,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> AssessmentRun:
    run = create_assessment_run(
        tenant_id=user.tenant_id,
        title=payload.title,
        task_family_id=payload.task_family_id,
        attempt_keys=payload.attempt_keys,
        policy=payload.policy,
        status_value=payload.status,
        created_by=user.user_id,
        panel_study=payload.panel_study,
    )
    audit(
        user,
        "create",
        "assessment_run",
        str(run.id),
        {
            "task_family_id": str(run.task_family_id),
            "attempt_keys": run.attempt_keys,
            "panel_study": run.panel_study,
        },
    )
    return run


@router.patch("/v1/assessment-runs/{run_id}", response_model=AssessmentRun)
def patch_run(
    run_id: UUID,
    payload: AssessmentRunUpdateRequest,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> AssessmentRun:
    run, changed = update_assessment_run(
        run_id=run_id,
        tenant_id=user.tenant_id,
        status_value=payload.status,
        policy_patch=payload.policy,
    )
    if changed:
        audit(
            user,
            "close",
            "assessment_run",
            str(run_id),
            {"status": payload.status},
        )
    if payload.policy is not None:
        audit(
            user,
            "update",
            "assessment_run",
            str(run_id),
            {"policy_fields": sorted(payload.policy.model_dump(exclude_none=True))},
        )
    return run


@router.get("/v1/assessment-runs/{run_id}", response_model=AssessmentRunDashboard)
def get_run_dashboard(
    run_id: UUID,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> AssessmentRunDashboard:
    dashboard = get_assessment_dashboard(run_id=run_id, tenant_id=user.tenant_id)
    audit(user, "read", "assessment_run", str(run_id), {"participant_count": len(dashboard.participants)})
    return dashboard


@router.post(
    "/v1/assessment-runs/{run_id}/score-jobs/retry-failed",
    response_model=AssessmentRunScoreRetryResponse,
)
def retry_failed_run_score_jobs(
    run_id: UUID,
    user: UserContext = Depends(
        require_roles("admin", "hiring_manager", "hiring_specialist")
    ),
) -> AssessmentRunScoreRetryResponse:
    response = retry_failed_assessment_score_jobs(
        run_id=run_id,
        tenant_id=user.tenant_id,
        request_id=get_request_id(),
    )
    audit(
        user,
        "requeue",
        "assessment_run_score_jobs",
        str(run_id),
        {
            "requeued": len(response.requeued),
            "remaining_failed": response.remaining_failed,
        },
    )
    return response


@router.get("/v1/assessment-runs/{run_id}/export.csv", response_class=Response)
def export_run_csv(
    run_id: UUID,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> Response:
    try:
        body = assessment_run_export_csv(run_id=run_id, tenant_id=user.tenant_id)
    except CohortReportStateError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Participant export data is inconsistent. Retry scoring for "
                "affected sessions or contact support."
            ),
        ) from exc
    except CohortReportUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Participant export is temporarily unavailable. Retry the "
                "request or contact support."
            ),
        ) from exc
    audit(user, "export", "assessment_run", str(run_id), {"format": "csv"})
    return Response(
        content=body,
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="assessment-run-{run_id}.csv"',
        },
    )


@router.get("/v1/assessment-runs/{run_id}/events.csv", response_class=Response)
def export_run_events_csv(
    run_id: UUID,
    user: UserContext = Depends(
        require_roles("admin", "hiring_manager", "hiring_specialist")
    ),
) -> Response:
    try:
        body = assessment_run_event_export_csv(
            run_id=run_id,
            tenant_id=user.tenant_id,
        )
    except CohortExportNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="assessment run not found",
        ) from exc
    except CohortExportUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Cohort event export is temporarily unavailable. Retry the "
                "request or contact support."
            ),
        ) from exc
    audit(user, "export", "assessment_run_events", str(run_id), {"format": "csv"})
    return Response(
        content=body,
        media_type="text/csv",
        headers={
            "Content-Disposition": (
                f'attachment; filename="assessment-run-{run_id}-events.csv"'
            ),
        },
    )


ResearchExportUser = Annotated[UserContext, Depends(require_roles("admin", "hiring_manager", "hiring_specialist"))]


@router.post(
    "/v1/assessment-runs/{run_id}/research-export/{kind}", status_code=202,
    responses={code: _RESEARCH_EXPORT_RESPONSES[code] for code in (404, 503)},
)
def post_run_research_export(run_id: UUID, kind: ResearchExportKind, user: ResearchExportUser) -> ResearchExportAccepted:
    return submit_research_export(run_id=run_id, kind=kind, user=user)


@router.get(
    "/v1/assessment-runs/{run_id}/research-export/jobs/{job_id}",
    responses={404: {"description": "Research export not found."}},
)
def get_run_research_export_job(run_id: UUID, job_id: UUID, user: ResearchExportUser) -> ResearchExportJobStatus:
    return research_export_job_status(tenant_id=user.tenant_id, run_id=run_id, job_id=job_id)


@router.get(
    "/v1/assessment-runs/{run_id}/research-export/jobs/{job_id}/download",
    response_class=Response,
    responses=_RESEARCH_EXPORT_RESPONSES,
)
def get_run_research_export_download(run_id: UUID, job_id: UUID, user: ResearchExportUser) -> Response:
    response = download_research_export(tenant_id=user.tenant_id, run_id=run_id, job_id=job_id)
    try:
        job = research_export_job_status(tenant_id=user.tenant_id, run_id=run_id, job_id=job_id)
        audit(user, "download", f"assessment_run_research_{job.kind}", str(run_id),
              {"job_id": str(job_id), "sha256": response.headers["X-Export-Sha256"]})
    except BaseException:
        response.archive.close()
        raise
    return response


@router.post("/v1/assessment-runs/{run_id}/participants", response_model=AssessmentParticipant, status_code=status.HTTP_201_CREATED)
def add_participant(
    run_id: UUID,
    payload: AssessmentParticipantCreateRequest,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> AssessmentParticipant:
    participant = create_assessment_participant(
        tenant_id=user.tenant_id,
        run_id=run_id,
        participant_label=payload.participant_label,
        participant_email=payload.participant_email,
    )
    audit(user, "create", "assessment_participant", str(participant.id), {"run_id": str(run_id)})
    return participant


@router.post(
    "/v1/assessment-runs/{run_id}/participants/{participant_id}/revoke",
    response_model=AssessmentParticipant,
)
def revoke_participant(
    run_id: UUID,
    participant_id: UUID,
    payload: AssessmentParticipantRevokeRequest,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> AssessmentParticipant:
    participant, changed = revoke_assessment_participant(
        tenant_id=user.tenant_id,
        run_id=run_id,
        participant_id=participant_id,
        revoked_by_user_id=user.user_id,
        reason=payload.reason,
    )
    if changed and (
        store.assessment_participants[participant_id].get("revoked_by_user_id")
        != ASSESSMENT_AUTOREVOKE_ACTOR_ID
    ):
        audit(
            user,
            "revoke",
            "assessment_participant",
            str(participant_id),
            {
                "run_id": str(run_id),
                "session_id": (
                    str(participant.session_id)
                    if participant.session_id is not None
                    else None
                ),
                "reason": participant.revoke_reason,
            },
        )
    return participant


@router.post("/v1/assessment-participants/{participant_id}/regenerate-link", response_model=AssessmentParticipant)
def regenerate_link(
    participant_id: UUID,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> AssessmentParticipant:
    participant = regenerate_assessment_link(participant_id=participant_id, tenant_id=user.tenant_id)
    audit(user, "update", "assessment_participant_link", str(participant_id))
    return participant


@router.post(
    "/v1/assessment-runs/{run_id}/send-invites",
    response_model=AssessmentInviteBatchResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": EmailOperatorErrorResponse,
            "description": "Email delivery is unavailable",
        }
    },
    dependencies=[
        Depends(
            rate_limit(
                "email_send",
                limit=EMAIL_SEND_RATE_LIMIT,
                window_seconds=RATE_LIMIT_WINDOW_SECONDS,
            )
        )
    ],
)
def send_run_invites(
    run_id: UUID,
    user: UserContext = Depends(
        require_roles("admin", "hiring_manager", "hiring_specialist")
    ),
) -> AssessmentInviteBatchResponse:
    request_id = get_request_id()
    if request_id is None:
        raise RuntimeError("request correlation is unavailable")
    try:
        result = send_assessment_run_invites(
            run_id=run_id,
            user=user,
            request_id=request_id,
        )
    except InviteDeliveryConfigError as exc:
        log_email_delivery_configuration_failure(
            exc,
            tenant_id=user.tenant_id,
            operation="send_invite_batch",
            resource_type="assessment_run",
            resource_id=str(run_id),
        )
        try:
            audit(
                user,
                "send_invite_batch_failed",
                "assessment_run",
                str(run_id),
                {
                    "provider": email_provider_audit_label(),
                    "error_class": exc.error_class,
                },
            )
        except Exception as audit_exc:
            log_email_delivery_failure_audit_failure(
                audit_exc,
                tenant_id=user.tenant_id,
                operation="send_invite_batch_failed",
                resource_type="assessment_run",
                resource_id=str(run_id),
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=public_email_delivery_error(),
        ) from exc
    try:
        audit(
            user,
            "send_invite_batch",
            "assessment_run",
            str(run_id),
            {
                "queued_count": result.queued_count,
                "skipped_count": result.skipped_count,
                "failed_count": result.failed_count,
            },
        )
    except Exception as audit_exc:
        log_email_delivery_success_audit_failure(
            audit_exc,
            tenant_id=user.tenant_id,
            operation="send_invite_batch",
            resource_type="assessment_run",
            resource_id=str(run_id),
            request_id=request_id,
        )
    return result


@router.post(
    "/v1/assessment-participants/{participant_id}/send-invite",
    response_model=EmailDelivery,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": EmailOperatorErrorResponse,
            "description": "Email delivery is unavailable",
        }
    },
    dependencies=[
        Depends(
            rate_limit(
                "email_send",
                limit=EMAIL_SEND_RATE_LIMIT,
                window_seconds=RATE_LIMIT_WINDOW_SECONDS,
            )
        )
    ],
)
def send_invite(
    participant_id: UUID,
    user: UserContext = Depends(
        require_roles("admin", "hiring_manager", "hiring_specialist")
    ),
) -> EmailDelivery:
    try:
        delivery = send_assessment_invite(
            participant_id=participant_id,
            user=user,
        )
    except InviteDeliveryConfigError as exc:
        log_email_delivery_configuration_failure(
            exc,
            tenant_id=user.tenant_id,
            operation="send_invite",
            resource_type="assessment_participant",
            resource_id=str(participant_id),
        )
        try:
            audit(
                user,
                "send_invite_failed",
                "assessment_participant",
                str(participant_id),
                {
                    "provider": email_provider_audit_label(),
                    "error_class": exc.error_class,
                },
            )
        except Exception as audit_exc:
            log_email_delivery_failure_audit_failure(
                audit_exc,
                tenant_id=user.tenant_id,
                operation="send_invite_failed",
                resource_type="assessment_participant",
                resource_id=str(participant_id),
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=public_email_delivery_error(),
        ) from exc
    except EmailTemplateError as exc:
        log_email_message_render_failure(
            exc,
            tenant_id=user.tenant_id,
            operation="send_invite",
            resource_type="assessment_participant",
            resource_id=str(participant_id),
        )
        try:
            audit(
                user,
                "send_invite_failed",
                "assessment_participant",
                str(participant_id),
                {
                    "provider": email_provider_audit_label(),
                    "error_class": type(exc).__name__,
                },
            )
        except Exception as audit_exc:
            log_email_delivery_failure_audit_failure(
                audit_exc,
                tenant_id=user.tenant_id,
                operation="send_invite_failed",
                resource_type="assessment_participant",
                resource_id=str(participant_id),
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=public_email_message_render_error(),
        ) from exc
    try:
        audit(
            user,
            "send_invite",
            "email_delivery",
            str(delivery.id),
            {
                "provider": email_provider_audit_label(),
                "kind": delivery.kind,
                "status": delivery.status,
                "assessment_participant_id": str(participant_id),
                "job_id": str(delivery.job_id),
            },
        )
    except Exception as audit_exc:
        log_email_delivery_success_audit_failure(
            audit_exc,
            tenant_id=user.tenant_id,
            operation="send_invite",
            resource_type="email_delivery",
            resource_id=str(delivery.id),
            request_id=get_request_id(),
            job_id=str(delivery.job_id),
            delivery_id=str(delivery.id),
        )
    return delivery


@router.post(
    "/v1/assessment-study-entry",
    response_model=StudyEntryResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"model": StudyEntryResponse, "description": "Repeat arrival resumed"},
        404: {"description": "Unknown link or mismatched study ids"},
        409: {"description": "Assessment run is closed"},
        429: {"description": "Rate limited"},
        503: {"description": "Study entry is not configured"},
    },
    dependencies=[
        Depends(
            rate_limit(
                "assessment_study_entry",
                limit=assessment_public_rate_limit,
                window_seconds=RATE_LIMIT_WINDOW_SECONDS,
            )
        )
    ],
)
def study_entry(
    payload: StudyEntryRequest,
    response: Response,
) -> StudyEntryResponse:
    """Study-URL arrival (WS19 P-7): unauthenticated find-or-create.

    The target tenant/run come from server config; the request carries only
    the pseudonymous Connect IDs. Repeat arrivals resume (200) instead of
    minting a duplicate (201).
    """
    participant, created = enter_study_participant(
        connect_participant_id=payload.participant_id,
        connect_assignment_id=payload.assignment_id,
        connect_project_id=payload.project_id,
        org_slug=payload.org_slug,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return StudyEntryResponse(start_url=participant.start_url)


@router.post(
    "/v1/assessment-open-entry",
    response_model=StudyEntryResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"model": StudyEntryResponse, "description": "Repeat arrival resumed"},
        404: {"description": "Unknown link or mismatched visitor id"},
        409: {"description": "Assessment run is closed"},
        429: {"description": "Rate limited"},
        503: {"description": "Open entry is not configured"},
    },
    dependencies=[
        Depends(
            rate_limit(
                "assessment_open_entry",
                limit=assessment_public_rate_limit,
                window_seconds=RATE_LIMIT_WINDOW_SECONDS,
            )
        )
    ],
)
def open_entry(payload: OpenEntryRequest, response: Response) -> StudyEntryResponse:
    participant, created = enter_open_participant(visitor_id=payload.visitor_id, org_slug=payload.org_slug)
    if not created:
        response.status_code = status.HTTP_200_OK
    return StudyEntryResponse(start_url=participant.start_url)


@router.post(
    "/v1/assessment-launch",
    response_model=AuthenticatedAssessmentLaunchResponse,
    response_model_exclude_none=True,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        Depends(
            rate_limit(
                "assessment_launch",
                limit=assessment_public_rate_limit,
                window_seconds=RATE_LIMIT_WINDOW_SECONDS,
            )
        )
    ],
)
def launch_assessment(
    payload: AssessmentLaunchRequest,
    request: Request,
    response: Response,
) -> AuthenticatedAssessmentLaunchResponse:
    launch, created = launch_assessment_session(token=payload.token, org_slug=request.headers.get("x-aiw-org-slug"))
    if not created:
        response.status_code = status.HTTP_200_OK
    return authenticated_launch(launch, request)


def authenticated_launch(launch: AssessmentLaunchResponse, request: Request) -> AuthenticatedAssessmentLaunchResponse:
    """Mint the candidate session token for a launch; shared by participant links and operator previews."""
    organization_slug = slug_for_organization_id(launch.organization_id)
    issued = issue_access_token(
        role=CANDIDATE_ROLE,
        user_id=launch.candidate_id,
        organization_id=launch.organization_id,
        expires_in_seconds=get_settings().candidate_session_token_ttl_seconds,
    )
    with with_principal(
        PrincipalContext(
            tenant_id=launch.organization_id,
            user_id=launch.candidate_id,
            actor_type="candidate_launch",
            roles=(CANDIDATE_ROLE,),
        )
    ):
        # Fail closed: unlike _record_slug_mismatch, audit failure blocks credential exposure.
        audit(
            UserContext(
                role=CANDIDATE_ROLE,
                user_id=launch.candidate_id,
                organization_id=launch.organization_id,
                org_slug=organization_slug,
            ),
            action="candidate_session_token_minted",
            resource_type="assessment_participant",
            resource_id=str(launch.participant_id),
            metadata={
                "participant_id": str(launch.participant_id),
                "candidate_id": launch.candidate_id,
                "tenant_id": launch.organization_id,
                "kid": issued.kid,
                "client_ip": client_ip(request),
            },
        )
    return AuthenticatedAssessmentLaunchResponse(
        **launch.model_dump(),
        access_token=issued.access_token,
        token_type=issued.token_type,
        expires_at=issued.expires_at,
        kid=issued.kid,
        organization_slug=organization_slug,
    )


@router.get("/v1/assessment-sessions/{session_id}/debrief", response_model=AssessmentDebrief)
def read_assessment_debrief(
    session_id: UUID,
    request: Request,
    response: Response,
    user: UserContext = Depends(require_roles("candidate")),
) -> AssessmentDebrief:
    version = read_poll_version(session_id, user, "debrief")
    if unchanged := poll_not_modified(request, version, session_id, user, "debrief"):
        return unchanged
    access = get_session_access(session_id)
    if (
        access is not None
        and access.tenant_id == user.tenant_id
        and access.candidate_id == user.user_id
    ):
        require_candidate_session_accessible(access)
        freeze_expired_session_if_due(session_id, tenant_id=user.tenant_id, session=access)
    body = get_assessment_debrief(session_id=session_id, tenant_id=user.tenant_id, candidate_id=user.user_id)
    set_poll_etag(response, version, session_id, user, "debrief")
    return body


@router.get(
    "/v1/assessment-sessions/{session_id}/self-assessment",
    response_model=SelfAssessmentStatus,
)
def read_self_assessment(
    session_id: UUID,
    request: Request,
    response: Response,
    user: UserContext = Depends(require_roles("candidate")),
) -> SelfAssessmentStatus:
    version = read_poll_version(session_id, user, "self-assessment")
    if unchanged := poll_not_modified(request, version, session_id, user, "self-assessment"):
        return unchanged
    access = get_session_access(session_id)
    if access is not None and access.tenant_id == user.tenant_id and access.candidate_id == user.user_id:
        require_candidate_session_accessible(access)
        freeze_expired_session_if_due(session_id, tenant_id=user.tenant_id, session=access)
    body = get_self_assessment_status(
        session_id=session_id, tenant_id=user.tenant_id, candidate_id=user.user_id,
    )
    set_poll_etag(response, version, session_id, user, "self-assessment")
    return body


@router.post(
    "/v1/assessment-sessions/{session_id}/self-assessment",
    response_model=SelfAssessmentStatus,
    status_code=status.HTTP_201_CREATED,
)
def submit_self_assessment(
    session_id: UUID,
    payload: SelfAssessmentRequest,
    user: UserContext = Depends(require_roles("candidate")),
) -> SelfAssessmentStatus:
    result = record_self_assessment(
        session_id=session_id, tenant_id=user.tenant_id, candidate_id=user.user_id,
        rating=payload.rating, comment=payload.comment,
    )
    audit(user, "create", "self_assessment", str(session_id), {})
    return result


@router.get(
    "/v1/assessment-sessions/{session_id}/self-reflection",
    response_model=SelfReflectionStatus,
)
def read_self_reflection(
    session_id: UUID,
    user: UserContext = Depends(require_roles("candidate")),
) -> SelfReflectionStatus:
    access = get_session_access(session_id)
    if (
        access is not None
        and access.tenant_id == user.tenant_id
        and access.candidate_id == user.user_id
    ):
        require_candidate_session_accessible(access)
        freeze_expired_session_if_due(session_id, tenant_id=user.tenant_id, session=access)
    return get_self_reflection_status(
        session_id=session_id,
        tenant_id=user.tenant_id,
        candidate_id=user.user_id,
    )


@router.post(
    "/v1/assessment-sessions/{session_id}/self-reflection",
    response_model=SelfReflectionStatus,
    status_code=status.HTTP_201_CREATED,
)
def submit_self_reflection(
    session_id: UUID,
    payload: SelfReflectionRequest,
    user: UserContext = Depends(require_roles("candidate")),
) -> SelfReflectionStatus:
    result = record_self_reflection(
        session_id=session_id,
        tenant_id=user.tenant_id,
        candidate_id=user.user_id,
        did_well=payload.did_well,
        improve_next=payload.improve_next,
    )
    audit(
        user,
        "create",
        "self_reflection",
        str(session_id),
        {},
    )
    return result


@router.post(
    "/v1/assessment-sessions/{session_id}/feedback-reaction",
    response_model=FeedbackReactionResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        404: {"description": "Session not found for this candidate"},
        409: {"description": "Feedback not shown yet, or reaction already recorded"},
    },
)
def submit_feedback_reaction(
    session_id: UUID,
    payload: FeedbackReactionRequest,
    user: UserContext = Depends(require_roles("candidate")),
) -> FeedbackReactionResponse:
    record_feedback_reaction(
        session_id=session_id,
        tenant_id=user.tenant_id,
        candidate_id=user.user_id,
        usefulness=payload.usefulness,
    )
    audit(user, "create", "feedback_reaction", str(session_id), {"usefulness": payload.usefulness})
    return FeedbackReactionResponse(recorded=True)
