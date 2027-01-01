from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.schemas.email import (
    EmailDeliveryReadinessCheck,
    EmailDeliveryReadinessChecks,
    EmailDeliveryReadinessStatus,
    EmailDeliveryReadinessResponse,
)
from app.schemas.jobs import (
    WorkerHealthResponse,
)
from app.services.assessment_invites import (
    InviteDeliveryConfig,
    InviteDeliveryConfigError,
    ensure_invite_delivery_routing_supported,
)
from app.services.email_operator_errors import (
    log_email_readiness_check_failure,
)
from app.services.candidate_scoring_preflight import (
    worker_health_ready_for_candidate_scoring,
)
from app.services.workers import get_worker_health
from app.services.job_errors import job_error_detail


def _worker_fleet_ready(health: WorkerHealthResponse) -> bool:
    # Email delivery and candidate scoring share the same worker fleet.
    return worker_health_ready_for_candidate_scoring(health)


def get_email_delivery_readiness(
    *,
    tenant_id: str,
    request_id: str,
) -> EmailDeliveryReadinessResponse:
    settings = get_settings()

    try:
        config = InviteDeliveryConfig.from_settings(settings)
        ensure_invite_delivery_routing_supported(tenant_id, config.provider)
    except InviteDeliveryConfigError as exc:
        transport_config_ready = False
        log_email_readiness_check_failure(
            request_id=request_id,
            tenant_id=tenant_id,
            check="transport",
            error_detail=job_error_detail(exc),
        )
    else:
        transport_config_ready = True

    check_reasons = None
    if (settings.email_provider or "").strip().lower() == "ses":
        check_reasons = {
            "webhook": "SES delivery-event ingestion is not wired for this provider."
        }

    try:
        worker_health = get_worker_health(tenant_id)
        worker_ready = _worker_fleet_ready(worker_health)
    except SQLAlchemyError as exc:
        worker_ready = False
        log_email_readiness_check_failure(
            request_id=request_id,
            tenant_id=tenant_id,
            check="worker",
            error_detail=job_error_detail(exc),
        )
    else:
        if not worker_ready:
            log_email_readiness_check_failure(
                request_id=request_id,
                tenant_id=tenant_id,
                check="worker",
                error_detail=(
                    "worker health is degraded: "
                    f"workers={len(worker_health.workers)}, "
                    f"stale_leases={worker_health.stale_leases}"
                ),
            )

    if not transport_config_ready:
        status = EmailDeliveryReadinessStatus.UNCONFIGURED
    elif worker_ready:
        status = EmailDeliveryReadinessStatus.HEALTHY
    else:
        status = EmailDeliveryReadinessStatus.DEGRADED

    return EmailDeliveryReadinessResponse(
        status=status,
        checks=EmailDeliveryReadinessChecks(
            transport=EmailDeliveryReadinessCheck.READY if transport_config_ready else EmailDeliveryReadinessCheck.UNAVAILABLE,
            webhook=EmailDeliveryReadinessCheck.NOT_APPLICABLE,
            worker=EmailDeliveryReadinessCheck.READY if worker_ready else EmailDeliveryReadinessCheck.UNAVAILABLE,
        ),
        check_reasons=check_reasons,
        request_id=request_id,
        checked_at=datetime.now(timezone.utc),
    )
