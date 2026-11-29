from fastapi import HTTPException

from app.db.router import get_session_for_current_tenant
from app.models.organizations import (
    TenantConfigModel,
)


# Longest paths first where one API family contains several portal features.
API_FEATURES = {
    "/v1/employer/dashboard": "dashboard",
    "/v1/employer/cases": "cases",
    "/v1/employer/review-queue": "review_queue",
    "/v1/employer/candidates": "candidates",
    "/v1/employer/reports": "reports",
    "/v1/employer/cohorts": "cohorts",
    "/v1/employer/reviewers": "review_queue",
    "/v1/employer/anchors": "calibration",
    "/v1/employer/workspace-settings": "governance",
    "/v1/org-portal/dashboard": "dashboard",
    "/v1/org-portal/staff": "team",
    "/v1/team": "team",
    "/v1/cases": "cases",
    "/v1/source-packs": "cases",
    "/v1/task-families": "cases",
    "/v1/business-context": "generator",
    "/v1/generator-conversations": "generator",
    "/v1/assessment-runs": "assessments",
    "/v1/assessment-participants": "assessments",
    "/v1/assessment-templates": "assessments",
    "/v1/analytics": "cohorts",
    "/v1/reports": "reports",
    "/v1/exports": "reports",
    "/v1/sessions": "candidates",
    "/v1/evidence-packets": "candidates",
    "/v1/appeals": "review_queue",
    "/v1/calibration": "calibration",
    "/v1/submissions": "submissions",
    "/v1/admin": "governance",
    "/v1/audit-logs": "governance",
    "/v1/redteam": "governance",
    "/v1/release-gates": "governance",
    "/v1/fairness": "governance",
    "/v1/jobs": "ops",
    "/v1/workers": "ops",
    "/v1/slo": "ops",
    "/v1/memory": "ops",
    "/v1/context": "ops",
    "/v1/dry-run-metrics": "demo",
}


def enforce_api_feature(user, path):
    if user.role == "candidate":
        return
    feature = next(
        (feature for prefix, feature in API_FEATURES.items() if path == prefix or path.startswith(prefix + "/")), None
    )
    if feature:
        with get_session_for_current_tenant() as db:
            if feature not in organization_config(db, user.organization_id).portal_features:
                raise HTTPException(404, "Not Found")


def organization_config(db, organization_id):
    config = db.get(TenantConfigModel, organization_id)
    if config is None:
        raise HTTPException(503, "Organization configuration is unavailable")
    return config
