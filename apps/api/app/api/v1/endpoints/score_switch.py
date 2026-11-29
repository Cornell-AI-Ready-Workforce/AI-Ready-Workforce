from typing import Annotated
from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.v1.endpoints.scenario_library_bundles import BundleRoute
from app.core.principal_context import PlatformOperatorContext, PrincipalContext, with_principal
from app.core.security import get_platform_operator_context
from app.db.router import TenantRoutingError
from app.db.platform_operator_audit import append_platform_operator_audit
from app.schemas.score_switch import ScoreSwitchPromote, ScoreSwitchResponse, ScoreSwitchReverse
from app.services.org_directory import OrganizationMissingError, get_organization
from app.services.score_switch import switch_scores
from app.services.score_version_audit import ScoreVersionAudit

router = APIRouter(prefix="/v1/operator/organizations", tags=["operator"], route_class=BundleRoute)
Operator = Annotated[PlatformOperatorContext, Depends(get_platform_operator_context)]


@contextmanager
def score_version_scope(organization_id: str, operator: PlatformOperatorContext, *, action: str, dry_run: bool):
    audit = ScoreVersionAudit()
    try:
        try:
            organization = get_organization(organization_id)
        except OrganizationMissingError as exc:
            raise HTTPException(404, {"error_code": "score_switch_organization_not_found",
                                      "detail": "Organization not found."}) from exc
        principal = PrincipalContext(tenant_id=organization.organization_id, user_id=operator.subject, actor_type="staff")
        with with_principal(principal):
            yield audit
    except Exception as exc:
        if not dry_run:
            append_platform_operator_audit(actor_subject=operator.subject, action=action,
                                           outcome="error", target_tenant_id=organization_id)
        if isinstance(exc, TenantRoutingError):
            raise HTTPException(503, {"error_code": "score_switch_tenant_unavailable",
                                      "detail": "Score serving is unavailable for this organization."}) from exc
        raise
    # The global ledger uses the shared engine after the tenant transaction commits.
    if not dry_run and audit.action is not None:
        append_platform_operator_audit(actor_subject=operator.subject, action=audit.action,
                                       outcome="success", target_tenant_id=organization_id)


def _switch(organization_id: str, operator: PlatformOperatorContext,
            body: ScoreSwitchReverse, dry_run: bool) -> ScoreSwitchResponse:
    action = "operator_score_version_promote" if isinstance(body, ScoreSwitchPromote) else "operator_score_version_reverse"
    with score_version_scope(organization_id, operator, action=action, dry_run=dry_run) as audit:
        return switch_scores(body, dry_run=dry_run, audit=audit)


@router.post("/{organization_id}/score-versions/promote")
def promote_score_versions(organization_id: str, body: ScoreSwitchPromote, operator: Operator,
                           dry_run: Annotated[bool, Query()]) -> ScoreSwitchResponse:
    """Check a chunk and make its stored versions current in one transaction."""
    return _switch(organization_id, operator, body, dry_run)


@router.post("/{organization_id}/score-versions/reverse")
def reverse_score_versions(organization_id: str, body: ScoreSwitchReverse, operator: Operator,
                           dry_run: Annotated[bool, Query()]) -> ScoreSwitchResponse:
    """Restore the saved serving rows and prior current runs in one transaction."""
    return _switch(organization_id, operator, body, dry_run)
