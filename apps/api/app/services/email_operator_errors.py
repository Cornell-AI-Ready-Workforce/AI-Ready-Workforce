from __future__ import annotations

import json
import logging
from typing import Any

from app.core.request_context import get_request_id
from app.services.job_errors import email_provider_error_fields, job_error_detail, stored_job_error_detail


# Operator wording ratified by user 2026-07-29 (rule 10 round).
PUBLIC_EMAIL_DELIVERY_UNAVAILABLE_DETAIL = (
    "Email delivery is currently unavailable. "
    "Check the email delivery configuration and retry."
)
PUBLIC_EMAIL_DELIVERY_UNAVAILABLE_CODE = "email_delivery_unavailable"
PUBLIC_EMAIL_DELIVERY_RETRYABLE_DETAIL = (
    "Email delivery is delayed and will retry automatically."
)
PUBLIC_EMAIL_DELIVERY_PERMANENT_DETAIL = (
    "Email delivery failed and will not retry. "
    "Review the invitation details and start a new send after correcting the issue."
)
PUBLIC_EMAIL_DELIVERY_IDEMPOTENCY_DETAIL = (
    "Email delivery could not be retried safely. "
    "Review the invitation and start a new send."
)
PUBLIC_EMAIL_DELIVERY_UNEXPECTED_DETAIL = (
    "Email delivery did not complete. "
    "Use the request ID to investigate the server logs."
)
PUBLIC_EMAIL_MESSAGE_RENDER_FAILURE_DETAIL = (
    "Participant invite could not be rendered. "
    "Inspect the server logs for this participant before retrying."
)
PUBLIC_EMAIL_MESSAGE_RENDER_FAILURE_CODE = "email_message_render_failed"

_DETAIL_BY_ERROR_CODE = {
    "email_config": PUBLIC_EMAIL_DELIVERY_UNAVAILABLE_DETAIL,
    "email_retryable": PUBLIC_EMAIL_DELIVERY_RETRYABLE_DETAIL,
    "email_permanent": PUBLIC_EMAIL_DELIVERY_PERMANENT_DETAIL,
    "email_idempotency_conflict": PUBLIC_EMAIL_DELIVERY_IDEMPOTENCY_DETAIL,
}
_RETRYABLE_ERROR_CLASSES = frozenset(
    {"retryable", "idempotency_concurrent"}
)

logger = logging.getLogger("aiw.email_delivery")


def public_email_delivery_error() -> dict[str, str]:
    return {
        "detail": PUBLIC_EMAIL_DELIVERY_UNAVAILABLE_DETAIL,
        "error_code": PUBLIC_EMAIL_DELIVERY_UNAVAILABLE_CODE,
    }


def public_email_message_render_error() -> dict[str, str]:
    return {
        "detail": PUBLIC_EMAIL_DELIVERY_UNEXPECTED_DETAIL,
        "error_code": PUBLIC_EMAIL_MESSAGE_RENDER_FAILURE_CODE,
    }


def operator_safe_email_error_detail(
    error_detail: str | None,
    *,
    error_code: str | None = None,
    error_class: str | None = None,
    terminal: bool = False,
) -> str | None:
    if error_detail is None:
        return None
    if terminal and (
        error_code == "email_retryable"
        or error_class in _RETRYABLE_ERROR_CLASSES
    ):
        return PUBLIC_EMAIL_DELIVERY_PERMANENT_DETAIL
    if error_code is not None:
        return _DETAIL_BY_ERROR_CODE.get(
            error_code,
            PUBLIC_EMAIL_DELIVERY_UNEXPECTED_DETAIL,
        )
    if error_class == "config":
        return PUBLIC_EMAIL_DELIVERY_UNAVAILABLE_DETAIL
    if error_class in _RETRYABLE_ERROR_CLASSES:
        return PUBLIC_EMAIL_DELIVERY_RETRYABLE_DETAIL
    if error_class == "idempotency_conflict":
        return PUBLIC_EMAIL_DELIVERY_IDEMPOTENCY_DETAIL
    if error_class == "internal_error":
        return PUBLIC_EMAIL_DELIVERY_UNEXPECTED_DETAIL
    if error_class is not None:
        return PUBLIC_EMAIL_DELIVERY_PERMANENT_DETAIL
    return PUBLIC_EMAIL_DELIVERY_UNEXPECTED_DETAIL


def log_email_delivery_configuration_failure(
    error: Exception,
    *,
    tenant_id: str,
    operation: str,
    resource_type: str,
    resource_id: str,
) -> None:
    logger.error(
        json.dumps(
            {
                "event": "email_delivery_configuration_failed",
                "request_id": get_request_id(),
                "tenant_id": tenant_id,
                "operation": operation,
                "resource_type": resource_type,
                "resource_id": resource_id,
                "error_class": getattr(error, "error_class", type(error).__name__),
                "error_detail": job_error_detail(error),
            },
            sort_keys=True,
        )
    )


def log_email_delivery_attempt_failure(
    error: Exception,
    *,
    request_id: str | None,
    tenant_id: str,
    job_id: str,
    delivery_id: str,
    attempt_count: int,
) -> None:
    payload: dict[str, Any] = {
        "event": "email_delivery_attempt_failed",
        "request_id": request_id,
        "tenant_id": tenant_id,
        "job_id": job_id,
        "delivery_id": delivery_id,
        "attempt_count": attempt_count,
        "error_class": getattr(error, "error_class", type(error).__name__),
    }
    payload.update(email_provider_error_fields(error))
    logger.error(json.dumps(payload, sort_keys=True))


def log_email_message_render_failure(
    error: Exception,
    *,
    tenant_id: str,
    operation: str,
    resource_type: str,
    resource_id: str,
) -> None:
    logger.error(
        json.dumps(
            {
                "event": "email_message_render_failed",
                "request_id": get_request_id(),
                "tenant_id": tenant_id,
                "operation": operation,
                "resource_type": resource_type,
                "resource_id": resource_id,
                "error_class": type(error).__name__,
                "error_detail": job_error_detail(error),
            },
            sort_keys=True,
        )
    )


def log_email_delivery_failure_audit_failure(
    error: Exception,
    *,
    tenant_id: str,
    operation: str,
    resource_type: str,
    resource_id: str,
    request_id: str | None = None,
    job_id: str | None = None,
    delivery_id: str | None = None,
) -> None:
    payload: dict[str, Any] = {
        "event": "email_delivery_failure_audit_failed",
        "request_id": request_id or get_request_id(),
        "tenant_id": tenant_id,
        "operation": operation,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "error_class": type(error).__name__,
        "error_detail": job_error_detail(error),
    }
    if job_id is not None:
        payload["job_id"] = job_id
    if delivery_id is not None:
        payload["delivery_id"] = delivery_id
    logger.error(
        json.dumps(payload, sort_keys=True)
    )


def log_email_delivery_success_audit_failure(
    error: Exception,
    *,
    tenant_id: str,
    operation: str,
    resource_type: str,
    resource_id: str,
    request_id: str | None = None,
    job_id: str | None = None,
    delivery_id: str | None = None,
) -> None:
    payload: dict[str, Any] = {
        "event": "email_delivery_success_audit_failed",
        "request_id": request_id or get_request_id(),
        "tenant_id": tenant_id,
        "operation": operation,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "error_class": type(error).__name__,
        "error_detail": job_error_detail(error),
    }
    if job_id is not None:
        payload["job_id"] = job_id
    if delivery_id is not None:
        payload["delivery_id"] = delivery_id
    logger.error(json.dumps(payload, sort_keys=True))


def log_email_delivery_state_update_failure(
    error: Exception,
    *,
    request_id: str | None,
    tenant_id: str,
    job_id: str,
    delivery_id: str,
    attempt_count: int,
    terminal: bool,
) -> None:
    logger.error(
        json.dumps(
            {
                "event": "email_delivery_state_update_failed",
                "request_id": request_id,
                "tenant_id": tenant_id,
                "job_id": job_id,
                "delivery_id": delivery_id,
                "attempt_count": attempt_count,
                "terminal": terminal,
                "error_class": type(error).__name__,
                "error_detail": job_error_detail(error),
            },
            sort_keys=True,
        )
    )


def log_email_readiness_check_failure(
    *,
    request_id: str,
    tenant_id: str,
    check: str,
    error_detail: str,
) -> None:
    logger.error(
        json.dumps(
            {
                "event": "email_readiness_check_failed",
                "request_id": request_id,
                "tenant_id": tenant_id,
                "check": check,
                "error_detail": stored_job_error_detail(error_detail),
            },
            sort_keys=True,
        )
    )
