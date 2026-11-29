from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.exc import SQLAlchemyError
from standardwebhooks.webhooks import EmptyWebhookSecretError
from svix.webhooks import Webhook

from app.core.config import get_settings
from app.schemas.email import (
    EmailDeliveryReadinessChecks,
    EmailDeliveryReadinessResponse,
)
from app.schemas.jobs import (
    WorkerHealthResponse,
)
from app.services.assessment_invites import (
    InviteDeliveryConfig,
    InviteDeliveryConfigError,
    invite_delivery_webhook_routing_supported,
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
        InviteDeliveryConfig.from_settings(settings)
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

    transport_ready = transport_config_ready

    email_provider = (settings.email_provider or "").strip().lower()
    webhook_secret = (settings.resend_webhook_secret or "").strip()
    if email_provider == "ses":
        webhook_status = "not_applicable"
        webhook_satisfied = True
        check_reasons = {
            "webhook": "SES delivery-event ingestion is not wired for this provider."
        }
    elif email_provider == "resend" and not invite_delivery_webhook_routing_supported(
        tenant_id,
        "resend",
    ):
        webhook_status = "unavailable"
        webhook_satisfied = False
        check_reasons = {
            "webhook": (
                "Resend event routing is unavailable for isolated-data tenants."
            )
        }
    elif not webhook_secret:
        webhook_status = "unavailable"
        webhook_satisfied = False
        check_reasons = None
        log_email_readiness_check_failure(
            request_id=request_id,
            tenant_id=tenant_id,
            check="webhook",
            error_detail="webhook verification secret is not configured",
        )
    else:
        try:
            Webhook(webhook_secret)
        except (ValueError, EmptyWebhookSecretError) as exc:
            webhook_status = "unavailable"
            webhook_satisfied = False
            check_reasons = None
            log_email_readiness_check_failure(
                request_id=request_id,
                tenant_id=tenant_id,
                check="webhook",
                error_detail=job_error_detail(exc),
            )
        else:
            webhook_status = "ready"
            webhook_satisfied = True
            check_reasons = None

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

    if not transport_ready:
        status = "unconfigured"
    elif webhook_satisfied and worker_ready:
        status = "healthy"
    else:
        status = "degraded"

    return EmailDeliveryReadinessResponse(
        status=status,
        checks=EmailDeliveryReadinessChecks(
            transport="ready" if transport_ready else "unavailable",
            webhook=webhook_status,
            worker="ready" if worker_ready else "unavailable",
        ),
        check_reasons=check_reasons,
        request_id=request_id,
        checked_at=datetime.now(timezone.utc),
    )
