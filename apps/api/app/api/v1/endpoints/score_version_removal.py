from typing import Annotated

from fastapi import APIRouter, Query

from app.api.v1.endpoints.scenario_library_bundles import BundleRoute
from app.api.v1.endpoints.score_switch import Operator, score_version_scope
from app.schemas.score_version_removal import ScoreVersionRemovalRequest, ScoreVersionRemovalResponse
from app.services.score_version_removal import remove_score_versions

router = APIRouter(prefix="/v1/operator/organizations", tags=["operator"], route_class=BundleRoute)


@router.post("/{organization_id}/score-versions/remove")
def remove_versions(organization_id: str, body: ScoreVersionRemovalRequest, operator: Operator,
                    dry_run: Annotated[bool, Query()]) -> ScoreVersionRemovalResponse:
    """Check unserved lab history and remove exactly the rows named by the payload digest."""
    with score_version_scope(organization_id, operator, action="operator_score_version_remove", dry_run=dry_run) as audit:
        return remove_score_versions(body, dry_run=dry_run, audit=audit)
