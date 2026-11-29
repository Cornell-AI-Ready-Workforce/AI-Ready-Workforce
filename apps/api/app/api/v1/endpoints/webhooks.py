from __future__ import annotations

import json
import logging
import re

from fastapi import APIRouter, HTTPException, Request, Response, status
from standardwebhooks.webhooks import EmptyWebhookSecretError
from starlette.concurrency import run_in_threadpool
from svix.webhooks import Webhook, WebhookVerificationError

from app.core.config import get_settings
from app.services.job_errors import job_error_detail
from app.services.resend_webhooks import (
    ResendWebhookPayloadError,
    UnsupportedResendEventType,
    _log,
    parse_verified_resend_event,
    persist_resend_webhook_event,
    process_resend_webhook_event,
)


router = APIRouter(prefix="/v1/webhooks", tags=["webhooks"])
logger = logging.getLogger("aiw.email_webhooks")

# COPY? Provisional operator-facing webhook configuration/signature details.
_MISSING_SECRET_DETAIL = "Resend webhook verification is not configured"
_INVALID_SECRET_DETAIL = "Resend webhook verification is misconfigured"
_INVALID_SIGNATURE_DETAIL = "Invalid Resend webhook signature"


@router.post(
    "/resend",
    status_code=status.HTTP_200_OK,
    response_class=Response,
)
async def ingest_resend_webhook(
    request: Request,
) -> Response:
    secret = (get_settings().resend_webhook_secret or "").strip()
    if not secret:
        logger.error(
            json.dumps(
                {
                    "event": "webhook_secret_unconfigured",
                    "configuration_key": "AIW_RESEND_WEBHOOK_SECRET",
                },
                sort_keys=True,
            )
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_MISSING_SECRET_DETAIL,
        )
    try:
        verifier = Webhook(secret)
    except (ValueError, EmptyWebhookSecretError) as exc:
        logger.error(
            json.dumps(
                {
                    "event": "webhook_secret_invalid",
                    "configuration_key": "AIW_RESEND_WEBHOOK_SECRET",
                },
                sort_keys=True,
            )
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_INVALID_SECRET_DETAIL,
        ) from exc

    raw_body = await request.body()
    try:
        verifier.verify(raw_body, dict(request.headers))
    except WebhookVerificationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_INVALID_SIGNATURE_DETAIL,
        ) from exc
    try:
        payload = json.loads(raw_body.decode())
    except json.JSONDecodeError as exc:
        # COPY? Provisional operator-facing malformed-payload detail.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Malformed Resend webhook payload: invalid JSON",
        ) from exc

    svix_id = (
        request.headers.get("svix-id")
        or request.headers.get("webhook-id")
        or ""
    )
    try:
        event = parse_verified_resend_event(
            svix_id=svix_id,
            payload=payload,
        )
    except UnsupportedResendEventType as exc:
        _log(
            "unsupported_event_type",
            svix_id=svix_id,
            error_detail=job_error_detail(exc),
            **({"event_type": str(exc)} if re.fullmatch(r"[a-z_]+(\.[a-z_]+)+", str(exc)) else {}),
        )
        return Response(status_code=status.HTTP_200_OK)
    except ResendWebhookPayloadError as exc:
        # COPY? Provisional operator-facing malformed-payload detail.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Malformed Resend webhook payload: {exc}",
        ) from exc

    persisted_event = await run_in_threadpool(
        persist_resend_webhook_event,
        event,
    )
    if persisted_event is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Resend delivery event could not be matched yet.",
        )
    await run_in_threadpool(
        process_resend_webhook_event,
        persisted_event,
    )
    return Response(status_code=status.HTTP_200_OK)
