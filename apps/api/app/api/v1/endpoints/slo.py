from fastapi import APIRouter, Depends, Query

from app.api.deps import require_roles
from app.core.security import UserContext
from app.schemas.jobs import SLOProbeResponse
from app.services.slo import run_slo_probes

router = APIRouter(prefix="/v1/slo", tags=["slo"])


@router.get("/probes", response_model=SLOProbeResponse)
def slo_probes(
    cache_ttl_seconds: float = Query(default=0.0, ge=0.0, le=60.0),
    user: UserContext = Depends(require_roles("admin")),
) -> SLOProbeResponse:
    return run_slo_probes(user.tenant_id, cache_ttl_seconds=cache_ttl_seconds)
