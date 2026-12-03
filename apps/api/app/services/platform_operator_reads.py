from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select

from app.core.principal_context import (
    PlatformOperatorContext,
    PrincipalContext,
    with_principal,
)
from app.db.router import TenantRoutingError, get_session_for_tenant
from app.models.assessments import (
    AssessmentParticipantModel,
    AssessmentRunModel,
)
from app.models.email import (
    EmailDeliveryModel,
)
from app.models.events import (
    EventLogModel,
)
from app.models.identity import (
    MembershipModel,
    UserModel,
)
from app.models.organizations import (
    OrganizationModel,
)
from app.models.entities import (
    ReportModel,
    ScoreResultModel,
)
from app.models.sessions import (
    SessionModel,
)
from app.db.session import SessionLocal
from app.schemas.operator import (
    OperatorOrganizationActivity,
    OperatorOrganizationActivityRead,
    OperatorOrganizationRecentSession,
    OperatorTenantFanoutResponse,
    OperatorTenantRead,
    OperatorTenantReadError,
    OperatorTenantUsage,
)
from app.schemas.score_protocols import retired_protocol_clause
from app.services import employer_read_models
from app.services.org_dashboard import SESSION_STARTED
from app.services.org_directory import (
    OrganizationMissingError,
    get_organization,
    list_organizations,
)
from app.core.staff_identity import WS23_ROLES
from app.db.platform_operator_audit import append_platform_operator_audit
from app.services.platform_operator_tenants import is_local_dedicated_tenant
from app.services.slo import get_queue_runtime_probe
from app.repositories.tenant_config import get_tenant_config


logger = logging.getLogger("aiw.platform_operator_reads")
_USAGE_WINDOW_DAYS = 30


class OperatorOrganizationNotFoundError(RuntimeError):
    """Raised when a drill-down target is absent from the global registry."""


def read_operator_participant_counts(db, tenant_id: str) -> dict:
    # Ops includes all entry paths without the employee roster's link/score joins.
    # These entry and completion rules intentionally match employee_population.
    participant, run, session, event = AssessmentParticipantModel, AssessmentRunModel, SessionModel, EventLogModel
    entries = select(event.session_id, func.min(event.created_at).label("entered_at")).where(
        event.tenant_id == tenant_id, event.event_type == SESSION_STARTED,
        event.producer == "session_lifecycle", event.actor == "system", event.trust_class == "server_authoritative",
    ).group_by(event.session_id).subquery()
    rows = db.execute(select(
        participant.id, participant.run_id, participant.attempt_group_id, participant.attempt_index,
        participant.submitted_at, run.attempt_keys, session.id.label("session_id"), entries.c.entered_at,
    ).join(run, and_(run.organization_id == participant.organization_id, run.id == participant.run_id))
        .outerjoin(session, and_(session.tenant_id == participant.organization_id, session.id == participant.session_id))
        .outerjoin(entries, entries.c.session_id == session.id)
        .where(participant.organization_id == tenant_id, participant.is_preview.is_(False),
            participant.revoked_at.is_(None), or_(session.id.is_(None),
                and_(session.status != "void", session.is_preview.is_(False)))))
    grouped = {}
    for row in rows:
        grouped.setdefault((row.run_id, row.attempt_group_id or row.id), []).append(row)
    entered_count = completed_count = 0
    timestamps = []
    for attempts in grouped.values():
        root = next((row for row in attempts if (row.attempt_index or 1) == 1), None)
        if root is None:
            continue
        eligible = [row for row in attempts if row.session_id is not None]
        entered = [row.entered_at for row in eligible if row.entered_at is not None]
        if entered:
            entered_count += 1
            timestamps.append(min(entered))
        by_index = {row.attempt_index or 1: row for row in eligible}
        required = len(root.attempt_keys)
        if required > 0 and all(i in by_index and by_index[i].submitted_at for i in range(1, required + 1)):
            completed_count += 1
            timestamps.append(max(by_index[i].submitted_at for i in range(1, required + 1)))
    return {
        "entered_count": entered_count,
        "completed_count": completed_count,
        "last_activity_at": max(timestamps) if timestamps else None,
    }


def read_operator_tenant_usage(
    tenant_id: str,
    *,
    now: datetime | None = None,
) -> OperatorTenantUsage:
    resolved_now = now or datetime.now(timezone.utc)
    window_start = resolved_now - timedelta(days=_USAGE_WINDOW_DAYS)
    eligible_session = and_(
        SessionModel.tenant_id == tenant_id,
        SessionModel.created_at >= window_start,
        SessionModel.status != "void",
        SessionModel.is_preview.is_(False),
    )
    with get_session_for_tenant(tenant_id) as db:
        sessions = db.execute(
            select(func.count()).select_from(SessionModel).where(eligible_session)
        ).scalar_one()
        emails_sent = db.execute(
            select(func.count())
            .select_from(EmailDeliveryModel)
            .where(
                EmailDeliveryModel.tenant_id == tenant_id,
                EmailDeliveryModel.sent_at.is_not(None),
                EmailDeliveryModel.sent_at >= window_start,
            )
        ).scalar_one()
        # A report on a retired score is not available (L541).
        reports_available = db.execute(
            select(func.count())
            .select_from(ReportModel)
            .join(
                SessionModel,
                and_(
                    SessionModel.tenant_id == ReportModel.tenant_id,
                    SessionModel.id == ReportModel.session_id,
                ),
            )
            .outerjoin(
                ScoreResultModel,
                and_(
                    ScoreResultModel.tenant_id == ReportModel.tenant_id,
                    ScoreResultModel.id == ReportModel.score_result_id,
                ),
            )
            .where(
                eligible_session,
                or_(ScoreResultModel.id.is_(None), ~retired_protocol_clause(ScoreResultModel.scoring_protocol)),
            )
        ).scalar_one()
    return OperatorTenantUsage(
        sessions=int(sessions),
        emails_sent=int(emails_sent),
        reports_available=int(reports_available),
    )


def _error_read(
    *,
    organization_id: str,
    slug: str,
    name: str,
    kind: str,
    isolation_tier: str | None,
    status: str,
    code: str,
    detail: str,
    portal_metadata: dict | None = None,
) -> OperatorTenantRead:
    return OperatorTenantRead(
        **(portal_metadata or {}),
        organization_id=organization_id,
        slug=slug,
        name=name,
        kind=kind,
        isolation_tier=isolation_tier,
        status=status,
        error=OperatorTenantReadError(code=code, detail=detail),
    )


def _read_tenant(
    *,
    operator: PlatformOperatorContext,
    organization_id: str,
    slug: str,
    name: str,
    kind: str,
) -> OperatorTenantRead:
    delegated = PrincipalContext(
        tenant_id=organization_id,
        user_id=operator.subject,
        actor_type="staff",
    )
    isolation_tier: str | None = None
    metadata = {}
    try:
        with SessionLocal() as db:
            organization = db.get(OrganizationModel, organization_id)
            metadata = {
                "allowed_email_domain": organization.allowed_email_domain,
                "created_at": organization.created_at,
                "organization_status": organization.status,
                "staff_count": db.scalar(
                    select(func.count()).select_from(MembershipModel)
                    .join(UserModel, UserModel.id == MembershipModel.user_id)
                    .where(MembershipModel.organization_id == organization_id, MembershipModel.role.in_(WS23_ROLES))
                ),
            }
        with with_principal(delegated):
            isolation_tier = get_tenant_config(organization_id).isolation_tier
            if isolation_tier == "dedicated" and not is_local_dedicated_tenant(organization_id, slug):
                return _error_read(
                    organization_id=organization_id,
                    slug=slug,
                    name=name,
                    kind=kind,
                    isolation_tier=isolation_tier,
                    status="unavailable",
                    portal_metadata=metadata,
                    code="dedicated_tenant_unavailable",
                    detail=(
                        "Dedicated deployments are not reachable from this "
                        "control plane."
                    ),
                )
            from app.services.scenarios import list_assignments
            from app.db.router import get_session_for_current_tenant

            with get_session_for_current_tenant() as db:
                counts = read_operator_participant_counts(db, organization_id)
                assigned = list_assignments(db, organization_id).items
                metadata.update(**counts, assigned_scenario_count=len(assigned), assigned_scenarios=assigned)
            health = get_queue_runtime_probe(organization_id)
            usage = read_operator_tenant_usage(organization_id)
        return OperatorTenantRead(
            **metadata,
            organization_id=organization_id,
            slug=slug,
            name=name,
            kind=kind,
            isolation_tier=isolation_tier,
            status="available",
            health=health,
            usage=usage,
        )
    except TenantRoutingError:
        return _error_read(
            organization_id=organization_id,
            slug=slug,
            name=name,
            kind=kind,
            isolation_tier=isolation_tier,
            status="error",
            portal_metadata=metadata,
            code="tenant_routing_failed",
            detail="Tenant operational data is unavailable.",
        )
    except Exception as exc:
        logger.warning(
            "operator tenant read failed tenant_id=%s error_type=%s",
            organization_id,
            type(exc).__name__,
        )
        return _error_read(
            organization_id=organization_id,
            slug=slug,
            name=name,
            kind=kind,
            isolation_tier=isolation_tier,
            status="error",
            portal_metadata=metadata,
            code="tenant_read_failed",
            detail="Tenant operational data is unavailable.",
        )


def _audit_drilldown_read(
    *,
    operator: PlatformOperatorContext,
    organization_id: str,
    action: str,
    outcome: str,
) -> None:
    append_platform_operator_audit(
        actor_subject=operator.subject,
        action=action,
        outcome=outcome,
        target_tenant_id=organization_id,
    )


def _registered_organization(
    *,
    operator: PlatformOperatorContext,
    organization_id: str,
    action: str,
):
    try:
        return get_organization(organization_id)
    except OrganizationMissingError as exc:
        _audit_drilldown_read(
            operator=operator,
            organization_id=organization_id,
            action=action,
            outcome="error",
        )
        raise OperatorOrganizationNotFoundError from exc


def read_operator_organization(
    *,
    operator: PlatformOperatorContext,
    organization_id: str,
) -> OperatorTenantRead:
    action = "operator_organization_health_usage_read"
    organization = _registered_organization(
        operator=operator,
        organization_id=organization_id,
        action=action,
    )
    item = _read_tenant(
        operator=operator,
        organization_id=organization.organization_id,
        slug=organization.slug,
        name=organization.name,
        kind=organization.kind,
    )
    _audit_drilldown_read(
        operator=operator,
        organization_id=organization.organization_id,
        action=action,
        outcome="success" if item.status == "available" else item.status,
    )
    return item


def _activity_error_read(
    *,
    organization_id: str,
    status: str,
    code: str,
    detail: str,
) -> OperatorOrganizationActivityRead:
    return OperatorOrganizationActivityRead(
        organization_id=organization_id,
        status=status,
        error=OperatorTenantReadError(code=code, detail=detail),
    )


def _read_tenant_activity(
    *,
    operator: PlatformOperatorContext,
    organization_id: str,
    slug: str,
) -> OperatorOrganizationActivityRead:
    delegated = PrincipalContext(
        tenant_id=organization_id,
        user_id=operator.subject,
        actor_type="staff",
    )
    try:
        with with_principal(delegated):
            isolation_tier = get_tenant_config(organization_id).isolation_tier
            if isolation_tier == "dedicated" and not is_local_dedicated_tenant(organization_id, slug):
                return _activity_error_read(
                    organization_id=organization_id,
                    status="unavailable",
                    code="dedicated_tenant_unavailable",
                    detail=(
                        "Dedicated deployments are not reachable from this "
                        "control plane."
                    ),
                )
            dashboard = employer_read_models.dashboard(organization_id)
        return OperatorOrganizationActivityRead(
            organization_id=organization_id,
            status="available",
            activity=OperatorOrganizationActivity(
                active_cases=dashboard.active_cases,
                awaiting_review=dashboard.awaiting_review,
                in_flight_jobs=dashboard.in_flight_jobs,
                scored_session_count=dashboard.scored_session_count,
                recent_sessions=[
                    OperatorOrganizationRecentSession(
                        id=item.id,
                        status=item.status,
                        review_status=item.review_status,
                        last_scored_at=item.last_scored_at,
                        created_at=item.created_at,
                        score_status=item.score_status,
                    )
                    for item in dashboard.recent_sessions
                ],
            ),
        )
    except TenantRoutingError:
        return _activity_error_read(
            organization_id=organization_id,
            status="error",
            code="tenant_routing_failed",
            detail="Tenant operational data is unavailable.",
        )
    except Exception as exc:
        logger.warning(
            "operator tenant activity read failed tenant_id=%s error_type=%s",
            organization_id,
            type(exc).__name__,
        )
        return _activity_error_read(
            organization_id=organization_id,
            status="error",
            code="tenant_read_failed",
            detail="Tenant operational data is unavailable.",
        )


def read_operator_organization_activity(
    *,
    operator: PlatformOperatorContext,
    organization_id: str,
) -> OperatorOrganizationActivityRead:
    action = "operator_organization_activity_read"
    organization = _registered_organization(
        operator=operator,
        organization_id=organization_id,
        action=action,
    )
    item = _read_tenant_activity(
        operator=operator,
        organization_id=organization.organization_id,
        slug=organization.slug,
    )
    _audit_drilldown_read(
        operator=operator,
        organization_id=organization.organization_id,
        action=action,
        outcome="success" if item.status == "available" else item.status,
    )
    return item


def fan_out_operator_tenant_reads(
    *,
    operator: PlatformOperatorContext,
    offset: int,
    limit: int,
    include_archived: bool = False,
) -> OperatorTenantFanoutResponse:
    organizations = list_organizations(include_archived=include_archived)
    page = organizations[offset : offset + limit]
    items: list[OperatorTenantRead] = []
    for organization in page:
        item = _read_tenant(
            operator=operator,
            organization_id=organization.organization_id,
            slug=organization.slug,
            name=organization.name,
            kind=organization.kind,
        )
        append_platform_operator_audit(
            actor_subject=operator.subject,
            action="operator_tenant_health_usage_read",
            outcome="success" if item.status == "available" else item.status,
            target_tenant_id=organization.organization_id,
        )
        items.append(item)
    return OperatorTenantFanoutResponse(
        items=items,
        total=len(organizations),
        offset=offset,
        limit=limit,
    )
