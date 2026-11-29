"""Email job adapter, delivery diagnostics, retry grant, and failure ordering."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.models.jobs import JobRunModel
from app.services.assessment_invites import (
    InviteDeliveryConfig,
    InviteDeliveryConfigError,
    InviteDeliveryError,
    InviteDeliveryIdempotencyConflictError,
    InviteDeliveryPermanentError,
    InviteDeliveryRetryableError,
    InviteMessage,
    get_invite_transport,
)
from app.services.email_deliveries import (
    begin_delivery_attempt,
    get_email_delivery,
    mark_delivery_failure,
    mark_delivery_sent,
)
from app.services.email_operator_errors import (
    log_email_delivery_attempt_failure,
    log_email_delivery_failure_audit_failure,
    log_email_delivery_state_update_failure,
    log_email_delivery_success_audit_failure,
    operator_safe_email_error_detail,
)
from app.services.job_errors import job_error_detail
from app.services.job_types import JobFailureDiagnostics

_EMAIL_DELIVERY_STATE_RETRY_GRANTED = "_delivery_state_retry_granted"
_EMAIL_DELIVERY_STATE_UPDATE_ERROR_CLASS = "delivery_state_update"


class _EmailDeliveryStateUpdateRetryableError(RuntimeError):
    error_class = _EMAIL_DELIVERY_STATE_UPDATE_ERROR_CLASS


def _classify_email_error(exc: Exception) -> str | None:
    from app.services.jobs import (
        ERROR_CODE_EMAIL_CONFIG,
        ERROR_CODE_EMAIL_IDEMPOTENCY_CONFLICT,
        ERROR_CODE_EMAIL_PERMANENT,
        ERROR_CODE_EMAIL_RETRYABLE,
    )

    if isinstance(exc, _EmailDeliveryStateUpdateRetryableError):
        return ERROR_CODE_EMAIL_RETRYABLE
    if isinstance(exc, InviteDeliveryConfigError):
        return ERROR_CODE_EMAIL_CONFIG
    if isinstance(exc, InviteDeliveryIdempotencyConflictError):
        return ERROR_CODE_EMAIL_IDEMPOTENCY_CONFLICT
    if isinstance(exc, InviteDeliveryRetryableError):
        return ERROR_CODE_EMAIL_RETRYABLE
    if isinstance(exc, InviteDeliveryPermanentError):
        return ERROR_CODE_EMAIL_PERMANENT
    return None


def _operator_safe_email_job_result(
    result_payload: dict[str, Any],
    *,
    terminal: bool,
) -> dict[str, Any]:
    safe = dict(result_payload)
    if (
        safe.get("error_detail") is not None
        and safe.get("error_code") != "job_not_ready"
    ):
        safe["error_detail"] = operator_safe_email_error_detail(
            str(safe["error_detail"]),
            error_code=(
                str(safe["error_code"])
                if safe.get("error_code") is not None
                else None
            ),
            terminal=terminal,
        )
    if safe.get("last_error_detail") is not None:
        safe["last_error_detail"] = operator_safe_email_error_detail(
            str(safe["last_error_detail"]),
            error_code=(
                str(safe["last_error_code"])
                if safe.get("last_error_code") is not None
                else None
            ),
            terminal=terminal,
        )
    return safe


def _handle_send_email(job: JobRunModel) -> dict[str, Any]:
    from app.services.jobs import _audit_system

    delivery_id = UUID(str(job.request_payload["delivery_id"]))
    provider = (get_settings().email_provider or "unconfigured").strip().lower()
    try:
        payload = begin_delivery_attempt(
            tenant_id=job.tenant_id,
            delivery_id=delivery_id,
            job_id=UUID(job.id),
            attempt_no=int(job.attempt_count),
        )
        if not payload.should_send:
            existing = get_email_delivery(
                tenant_id=job.tenant_id,
                delivery_id=delivery_id,
            )
            if existing is None:
                raise InviteDeliveryPermanentError(
                    "email delivery not found",
                    error_class="delivery_not_found",
                )
            return existing.model_dump(mode="json")

        config = InviteDeliveryConfig.from_settings()
        provider = config.provider
        result = get_invite_transport().send(
            config,
            InviteMessage(
                recipient_email=payload.recipient_email,
                subject=payload.subject,
                html_body=payload.html_body,
                text_body=payload.text_body,
            ),
            idempotency_key=payload.idempotency_key,
        )
        try:
            sent = mark_delivery_sent(
                tenant_id=job.tenant_id,
                delivery_id=delivery_id,
                attempt_no=int(job.attempt_count),
                provider_message_id=result.provider_message_id,
            )
        except OperationalError as state_exc:
            raw_request_id = job.request_payload.get("request_id")
            log_email_delivery_state_update_failure(
                state_exc,
                request_id=(
                    raw_request_id
                    if isinstance(raw_request_id, str)
                    else None
                ),
                tenant_id=job.tenant_id,
                job_id=job.id,
                delivery_id=str(delivery_id),
                attempt_count=int(job.attempt_count),
                terminal=(
                    int(job.attempt_count) >= int(job.max_attempts)
                ),
            )
            raise _EmailDeliveryStateUpdateRetryableError(
                "email_delivery_state_update_unavailable"
            ) from state_exc
        try:
            _audit_system(
                job.tenant_id,
                "send_email",
                "email_delivery",
                str(delivery_id),
                {
                    "attempt": int(job.attempt_count),
                    "kind": sent.kind,
                    "provider": provider,
                    "provider_message_id": result.provider_message_id,
                    "status": sent.status,
                },
            )
        except Exception as audit_exc:
            raw_request_id = job.request_payload.get("request_id")
            log_email_delivery_success_audit_failure(
                audit_exc,
                tenant_id=job.tenant_id,
                operation="send_email",
                resource_type="email_delivery",
                resource_id=str(delivery_id),
                request_id=(
                    raw_request_id
                    if isinstance(raw_request_id, str)
                    else None
                ),
                job_id=job.id,
                delivery_id=str(delivery_id),
            )
        return sent.model_dump(mode="json")
    except InviteDeliveryError as exc:
        raw_request_id = job.request_payload.get("request_id")
        log_email_delivery_attempt_failure(
            exc,
            request_id=(
                raw_request_id
                if isinstance(raw_request_id, str)
                else None
            ),
            tenant_id=job.tenant_id,
            job_id=job.id,
            delivery_id=str(delivery_id),
            attempt_count=int(job.attempt_count),
        )
        terminal = (
            not exc.retryable
            or int(job.attempt_count) >= int(job.max_attempts)
        )
        state_update_error: OperationalError | None = None
        try:
            # The handler holds no job lock, so the write locks the job before the delivery.
            failed = mark_delivery_failure(
                tenant_id=job.tenant_id,
                delivery_id=delivery_id,
                job_id=job.id,
                attempt_no=int(job.attempt_count),
                error_class=exc.error_class,
                error_detail=job_error_detail(exc),
                terminal=terminal,
                lock_job=True,
            )
            failure_status = failed.status if failed is not None else None
        except Exception as failure_exc:
            failure_status = "unrecorded"
            failure_record_error_class = getattr(
                failure_exc,
                "error_class",
                type(failure_exc).__name__,
            )
            log_email_delivery_state_update_failure(
                failure_exc,
                request_id=(
                    raw_request_id
                    if isinstance(raw_request_id, str)
                    else None
                ),
                tenant_id=job.tenant_id,
                job_id=job.id,
                delivery_id=str(delivery_id),
                attempt_count=int(job.attempt_count),
                terminal=terminal,
            )
            if isinstance(failure_exc, OperationalError):
                state_update_error = failure_exc
        else:
            failure_record_error_class = None
        if failure_status is None:
            # A later attempt owns the delivery; record no failure for this attempt.
            raise
        metadata: dict[str, Any] = {
            "attempt": int(job.attempt_count),
            "error_class": exc.error_class,
            "provider": provider,
            "status": failure_status,
        }
        if failure_record_error_class is not None:
            metadata["failure_record_error_class"] = (
                failure_record_error_class
            )
        if exc.provider_status is not None:
            metadata["provider_status"] = exc.provider_status
        if exc.provider_error_type is not None:
            metadata["provider_error_type"] = exc.provider_error_type
        try:
            _audit_system(
                job.tenant_id,
                "send_email_failed",
                "email_delivery",
                str(delivery_id),
                metadata,
            )
        except Exception as audit_exc:
            raw_request_id = job.request_payload.get("request_id")
            log_email_delivery_failure_audit_failure(
                audit_exc,
                tenant_id=job.tenant_id,
                operation="send_email_failed",
                resource_type="email_delivery",
                resource_id=str(delivery_id),
                request_id=(
                    raw_request_id
                    if isinstance(raw_request_id, str)
                    else None
                ),
                job_id=job.id,
                delivery_id=str(delivery_id),
            )
        if state_update_error is not None:
            raise _EmailDeliveryStateUpdateRetryableError(
                "email_delivery_state_update_unavailable"
            ) from state_update_error
        raise


def _record_email_failure_diagnostics(job: JobRunModel, exc: Exception) -> JobFailureDiagnostics:
    raw_request_id = job.request_payload.get("request_id")
    raw_delivery_id = job.request_payload.get("delivery_id")
    diagnostics = JobFailureDiagnostics(
        request_id=raw_request_id if isinstance(raw_request_id, str) else None,
        delivery_id=str(raw_delivery_id) if raw_delivery_id is not None else None,
    )
    if not isinstance(exc, InviteDeliveryError):
        log_email_delivery_attempt_failure(
            exc,
            request_id=diagnostics.request_id,
            tenant_id=job.tenant_id,
            job_id=job.id,
            delivery_id=diagnostics.delivery_id or "",
            attempt_count=int(job.attempt_count),
        )
    return diagnostics


def _grant_email_state_retry_before_failure_write(job: JobRunModel, exc: Exception) -> None:
    if (
        isinstance(exc, _EmailDeliveryStateUpdateRetryableError)
        and int(job.attempt_count) >= int(job.max_attempts)
        and not job.request_payload.get(_EMAIL_DELIVERY_STATE_RETRY_GRANTED)
    ):
        request_payload = dict(job.request_payload)
        request_payload[_EMAIL_DELIVERY_STATE_RETRY_GRANTED] = True
        job.request_payload = request_payload
        job.max_attempts = int(job.attempt_count) + 1


def _mark_email_delivery_before_failure_write(
    job: JobRunModel,
    exc: Exception,
    error_code: str,
    error_detail: str,
    terminal_failure: bool,
    diagnostics: JobFailureDiagnostics,
) -> None:
    delivery_id = diagnostics.delivery_id
    if not isinstance(exc, (InviteDeliveryError, _EmailDeliveryStateUpdateRetryableError)) and delivery_id is not None:
        try:
            # The runner holds the job row lock here; locking it again would deadlock.
            mark_delivery_failure(
                tenant_id=job.tenant_id,
                delivery_id=UUID(delivery_id),
                job_id=job.id,
                attempt_no=int(job.attempt_count),
                error_class=error_code,
                error_detail=error_detail or "",
                terminal=terminal_failure,
                lock_job=False,
                only_if_queued=True,
            )
        except Exception as state_exc:
            log_email_delivery_state_update_failure(
                state_exc,
                request_id=diagnostics.request_id,
                tenant_id=job.tenant_id,
                job_id=job.id,
                delivery_id=delivery_id,
                attempt_count=int(job.attempt_count),
                terminal=terminal_failure,
            )
