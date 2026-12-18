"""Resolve public entry targets under a tenant-scoped principal."""
from fastapi import HTTPException

from app.core.principal_context import PrincipalContext, with_principal
from app.models.assessments import AssessmentRunModel
from app.services.org_portal import organization_entry_ids, shared_portal_session


def scenario_unavailable() -> HTTPException:
    return HTTPException(503, {
        "error_code": "scenario_unavailable",
        "detail": "Tryout entry is not configured",
    })


def org_entry_target(org_slug, kind, *, keyed_tryout=False):
    tenant_id, run_id = organization_entry_ids(org_slug, kind)
    with with_principal(PrincipalContext(
        tenant_id=tenant_id, user_id=f"{kind}_entry", actor_type="candidate_launch",
        roles=("candidate",), shared_tier_only=True,
    )), shared_portal_session(tenant_id) as db:
        if run_id is None:
            if keyed_tryout:
                raise scenario_unavailable()
            raise HTTPException(503, f"{kind} entry is not configured for organization {org_slug}")
        run = db.get(AssessmentRunModel, run_id)
        if run is None or run.organization_id != tenant_id:
            raise HTTPException(404, "assessment run not found")
    return tenant_id, run_id
