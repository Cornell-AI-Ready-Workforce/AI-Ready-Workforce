from __future__ import annotations

import logging
from contextlib import contextmanager

from app.core.principal_context import (
    PlatformOperatorContext,
    PrincipalContext,
    with_principal,
)
from app.db.router import TenantRoutingError
from app.core.security import UserContext
from app.schemas.contracts import AssessmentRunListResponse
from app.services.assessment_runs_lifecycle import list_assessment_runs
from app.services.org_directory import OrganizationMissingError, get_organization
from app.db.platform_operator_audit import append_platform_operator_audit

logger = logging.getLogger("aiw.platform_operator_research_exports")


class OperatorResearchOrganizationNotFoundError(RuntimeError):
    """Raised when the target is absent from the server-owned registry."""


class OperatorResearchExportUnavailableError(RuntimeError):
    """Raised when the target organization cannot be read safely."""


def _audit(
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


def _registered_organization_id(
    *,
    operator: PlatformOperatorContext,
    organization_id: str,
    action: str,
) -> str:
    try:
        organization = get_organization(organization_id)
    except OrganizationMissingError as exc:
        _audit(
            operator=operator,
            organization_id=organization_id,
            action=action,
            outcome="error",
        )
        raise OperatorResearchOrganizationNotFoundError from exc
    return organization.organization_id


def _delegated_principal(
    *, operator: PlatformOperatorContext, organization_id: str
) -> PrincipalContext:
    return PrincipalContext(
        tenant_id=organization_id,
        user_id=operator.subject,
        actor_type="staff",
    )


@contextmanager
def operator_research_export_scope(*, operator: PlatformOperatorContext, organization_id: str, action: str):
    resolved_id = _registered_organization_id(
        operator=operator, organization_id=organization_id, action=action,
    )
    try:
        with with_principal(_delegated_principal(operator=operator, organization_id=resolved_id)):
            yield UserContext(
                role="platform_operator", user_id=operator.subject,
                organization_id=resolved_id, org_slug=resolved_id,
            )
    except Exception:
        _audit(operator=operator, organization_id=resolved_id, action=action, outcome="error")
        raise
    _audit(operator=operator, organization_id=resolved_id, action=action, outcome="success")


def list_operator_assessment_runs(
    *,
    operator: PlatformOperatorContext,
    organization_id: str,
) -> AssessmentRunListResponse:
    action = "operator_assessment_run_list"
    resolved_id = _registered_organization_id(
        operator=operator,
        organization_id=organization_id,
        action=action,
    )
    try:
        with with_principal(
            _delegated_principal(operator=operator, organization_id=resolved_id)
        ):
            items = list_assessment_runs(tenant_id=resolved_id)
    except TenantRoutingError as exc:
        _audit(
            operator=operator,
            organization_id=resolved_id,
            action=action,
            outcome="error",
        )
        raise OperatorResearchExportUnavailableError from exc
    except Exception as exc:
        logger.warning(
            "operator assessment run list failed tenant_id=%s error_type=%s",
            resolved_id,
            type(exc).__name__,
        )
        _audit(
            operator=operator,
            organization_id=resolved_id,
            action=action,
            outcome="error",
        )
        raise OperatorResearchExportUnavailableError from exc
    _audit(
        operator=operator,
        organization_id=resolved_id,
        action=action,
        outcome="success",
    )
    return AssessmentRunListResponse(items=items)
