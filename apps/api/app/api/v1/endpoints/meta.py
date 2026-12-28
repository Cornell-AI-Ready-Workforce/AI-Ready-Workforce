from anyio import CapacityLimiter, to_thread
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.pool import QueuePool

from app.api.deps import require_roles
from app.core.config import get_settings
from app.core.runtime_mode import is_production
from app.core.request_context import get_request_id
from app.core.security import HIRING_ROLES, UserContext
from app.core.token_secrets import validate_jwt_signing_keys
from app.providers.model_catalog import get_model_options_snapshot
from app.schemas.email import (
    EmailDeliveryReadinessResponse,
)
from app.schemas.common import (
    MetaVersion,
    ModelOptionsResponse,
)
from app.services.email_readiness import get_email_delivery_readiness
from app.repositories.store import store

router = APIRouter()
_READINESS_LIMITER = CapacityLimiter(2)
_READINESS_ENGINE = create_engine(
    get_settings().database_url,
    poolclass=QueuePool,
    pool_size=1,
    max_overflow=0,
    pool_timeout=0.5,
    pool_pre_ping=True,
    connect_args={
        "connect_timeout": 2,
        "options": "-c statement_timeout=2000",
        "application_name": "aiw-readiness",
        "tcp_user_timeout": 3000,
        "keepalives": 1,
        "keepalives_idle": 5,
        "keepalives_interval": 2,
        "keepalives_count": 2,
    } if get_settings().database_url.startswith("postgresql") else {},
)


def _probe_database() -> None:
    with _READINESS_ENGINE.connect() as db:
        db.execute(text("SELECT 1"))


@router.get("/health")
def health() -> dict[str, str]:
    """Liveness only: the process is up. Stays cheap and dependency-free so a
    transient DB blip never restarts a healthy task. Readiness lives at
    /v1/meta/ready."""
    return {"status": "ok"}


@router.get("/v1/meta/ready")
async def ready() -> dict[str, object]:
    """Readiness gate the ECS/ALB health check targets (not /health).

    The API is only ready once it can reach the database and resolve its active
    JWT signing key. A task that booted but cannot reach RDS or read its signing
    key from Secrets Manager must report not-ready so the deployment circuit
    breaker catches the broken rollout at deploy time instead of it surfacing as
    live 500s. Fails loud with 503 rather than reporting ready (rule 6).

    Unauthenticated (like /health) so the container health check can curl it;
    the round-trip is SELECT 1, which touches no RLS-protected table.
    """
    failed: list[str] = []
    settings = get_settings()

    try:
        # Neither the request connection pool nor its thread limiter can delay readiness.
        await to_thread.run_sync(_probe_database, limiter=_READINESS_LIMITER)
        database_ok = True
    except Exception:
        # A readiness probe must never itself 500 — any DB error means
        # not-ready. We deliberately don't echo the error (unauthenticated
        # endpoint); the named failure is enough for ops to act.
        database_ok = False
        failed.append("database")

    try:
        validate_jwt_signing_keys(
            signing_keys=settings.jwt_signing_keys,
            active_kid=settings.jwt_active_kid,
        )
        signing_key_ok = True
    except RuntimeError:
        signing_key_ok = False
    if not signing_key_ok:
        failed.append("signing_key")

    if failed:
        # Use the app's standard error envelope (the global handler stringifies
        # detail); name the failed dependencies so ops sees what's unavailable.
        raise HTTPException(
            status_code=503,
            detail=f"not_ready: {', '.join(failed)} unavailable",
        )
    return {"status": "ready", "checks": {"database": database_ok, "signing_key": signing_key_ok}}


@router.get("/v1/meta/version", response_model=MetaVersion)
def meta_version() -> MetaVersion:
    settings = get_settings()
    return MetaVersion(
        production=is_production(settings.runtime_env),
        api_version=settings.api_version,
        schema_version=settings.schema_version,
        git_sha=settings.git_sha,
        release_tag=settings.release_tag,
    )


@router.get(
    "/v1/meta/email-readiness",
    response_model=EmailDeliveryReadinessResponse,
    response_model_exclude_none=True,
)
def email_readiness(
    user: UserContext = Depends(require_roles(*HIRING_ROLES)),
) -> EmailDeliveryReadinessResponse:
    request_id = get_request_id()
    if request_id is None:
        raise RuntimeError("request correlation is unavailable")
    return get_email_delivery_readiness(
        tenant_id=user.tenant_id,
        request_id=request_id,
    )


@router.get("/v1/meta/model-options", response_model=ModelOptionsResponse)
def model_options() -> ModelOptionsResponse:
    try:
        return get_model_options_snapshot()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/v1/meta/tier-status")
def tier_status() -> dict:
    """Phase 3 — operational tier status of this deployment.

    Reports the configured ``AIW_DEPLOY_TIER`` (``shared`` or
    ``dedicated``), the dedicated tenant identifier (when applicable),
    and the count of tenants currently flipped to ``isolation_tier=
    isolated_data``. Surfaces enough information for an ops smoke check
    that a fresh dedicated deploy was bootstrapped correctly without
    exposing per-tenant data.
    """
    settings = get_settings()
    isolated_tenant_count = sum(1 for _ in store.tenant_databases.values())
    return {
        "deploy_tier": settings.deploy_tier,
        "dedicated_tenant_id": settings.dedicated_tenant_id,
        "dedicated_tenant_slug": settings.dedicated_tenant_slug,
        "dedicated_tenant_display_name": settings.dedicated_tenant_display_name,
        "isolated_tenant_count": isolated_tenant_count,
    }
