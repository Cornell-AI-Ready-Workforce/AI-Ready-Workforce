from __future__ import annotations

import random
import time
from dataclasses import dataclass
from datetime import datetime
from email.utils import parseaddr
from typing import Any, Callable, Literal, Protocol
from urllib.parse import urlsplit

import resend
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    NoCredentialsError,
    PartialCredentialsError,
)
from resend.exceptions import ResendError

from app.core.config import Settings, get_settings
from app.core.token_secrets import get_assessment_token_secret
from app.services.email_templates import render_email_template

ASSESSMENT_INVITE_SUBJECT = "Your AI-Ready Workforce assessment invitation"
ORG_INVITE_SUBJECT = "Join your team on AI-Ready Workforce"
PRODUCT_NAME = "AI-Ready Workforce"
EmailProvider = Literal["resend", "ses"]
_EXPECTED_TOKEN_SECRET_ERROR_PREFIXES = (
    "assessment_launch_token_secret_",
    "jwt_active_signing_key_missing",
    "jwt_signing_key_insecure_default:",
    "jwt_signing_key_too_short:",
)
def is_invite_token_configuration_error(error: RuntimeError) -> bool:
    return str(error).startswith(_EXPECTED_TOKEN_SECRET_ERROR_PREFIXES)


def _validate_sender_email(value: str) -> None:
    try:
        _display_name, mailbox = parseaddr(value.strip(), strict=True)
    except ValueError:
        mailbox = ""
    if mailbox.count("@") != 1:
        raise InviteDeliveryConfigError(
            "AIW_EMAIL_FROM must contain a valid sender email address"
        )


class InviteDeliveryError(RuntimeError):
    """Base class for typed outbound-invite delivery failures."""

    error_class = "unknown"
    retryable = False

    def __init__(
        self,
        detail: str,
        *,
        provider_status: int | None = None,
        provider_error_type: str | None = None,
        error_class: str | None = None,
    ) -> None:
        super().__init__(detail)
        self.provider_status = provider_status
        self.provider_error_type = provider_error_type
        if error_class is not None:
            self.error_class = error_class


class InviteDeliveryConfigError(InviteDeliveryError):
    """Raised when invite delivery is not configured safely."""

    error_class = "config"


def invite_delivery_webhook_routing_supported(
    tenant_id: str,
    provider: EmailProvider,
) -> bool:
    if provider != "resend":
        return True
    from app.repositories.tenant_config import get_tenant_config

    return get_tenant_config(tenant_id).isolation_tier != "isolated_data"


def ensure_invite_delivery_routing_supported(
    tenant_id: str,
    provider: EmailProvider,
) -> None:
    if not invite_delivery_webhook_routing_supported(tenant_id, provider):
        raise InviteDeliveryConfigError(
            "Resend webhook routing is unavailable for isolated-data tenants"
        )


class InviteDeliveryPermanentError(InviteDeliveryError):
    """Raised when retrying the same invite request cannot succeed."""

    error_class = "permanent"


class InviteDeliveryRetryableError(InviteDeliveryError):
    """Raised when the durable job system should retry the invite."""

    error_class = "retryable"
    retryable = True


class InviteDeliveryIdempotencyConflictError(InviteDeliveryPermanentError):
    """Raised when a key was previously used with a different payload."""

    error_class = "idempotency_conflict"


@dataclass(frozen=True)
class InviteDeliveryConfig:
    api_key: str | None
    from_email: str
    app_base_url: str
    provider: EmailProvider = "resend"
    ses_region: str | None = None

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "InviteDeliveryConfig":
        configured = settings or get_settings()
        provider = _email_provider(configured)
        api_key = (configured.resend_api_key or "").strip()
        from_email = (configured.email_from or "").strip()
        ses_region = (configured.ses_region or "").strip()
        app_base_url = (configured.app_base_url or "").strip()
        if provider == "resend" and not api_key:
            raise InviteDeliveryConfigError("AIW_RESEND_API_KEY is not configured")
        if provider == "ses" and not ses_region:
            raise InviteDeliveryConfigError("AIW_SES_REGION is not configured")
        if not from_email:
            raise InviteDeliveryConfigError("AIW_EMAIL_FROM is not configured")
        _validate_sender_email(from_email)
        if not app_base_url:
            raise InviteDeliveryConfigError("AIW_APP_BASE_URL is not configured")

        try:
            parsed = urlsplit(app_base_url)
        except ValueError as exc:
            raise InviteDeliveryConfigError(str(exc)) from exc
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.query
            or parsed.fragment
        ):
            raise InviteDeliveryConfigError(
                "AIW_APP_BASE_URL must be an absolute HTTP(S) URL without a query or fragment"
            )
        try:
            get_assessment_token_secret()
        except RuntimeError as exc:
            if not is_invite_token_configuration_error(exc):
                raise
            raise InviteDeliveryConfigError(str(exc)) from exc
        return cls(
            api_key=api_key or None,
            from_email=from_email,
            app_base_url=app_base_url.rstrip("/"),
            provider=provider,
            ses_region=ses_region or None,
        )


def _email_provider(settings: Settings) -> EmailProvider:
    provider = (settings.email_provider or "").strip().lower()
    if not provider:
        raise InviteDeliveryConfigError("AIW_EMAIL_PROVIDER is not configured")
    if provider not in {"resend", "ses"}:
        raise InviteDeliveryConfigError(
            "AIW_EMAIL_PROVIDER must be one of: resend, ses"
        )
    return provider


def email_provider_audit_label(settings: Settings | None = None) -> str:
    provider = ((settings or get_settings()).email_provider or "").strip().lower()
    return provider if provider in {"resend", "ses"} else "unconfigured"


@dataclass(frozen=True)
class InviteMessage:
    recipient_email: str
    subject: str
    html_body: str
    text_body: str


@dataclass(frozen=True)
class InviteDeliveryResult:
    provider_message_id: str


class InviteTransport(Protocol):
    def send(
        self,
        config: InviteDeliveryConfig,
        message: InviteMessage,
        *,
        idempotency_key: str,
    ) -> InviteDeliveryResult: ...


class ResendInviteTransport:
    def __init__(
        self,
        *,
        sender: Callable[..., Any] = resend.Emails.send,
    ) -> None:
        self._sender = sender

    def send(
        self,
        config: InviteDeliveryConfig,
        message: InviteMessage,
        *,
        idempotency_key: str,
    ) -> InviteDeliveryResult:
        resend.api_key = config.api_key
        try:
            response = self._sender(
                {
                    "from": config.from_email,
                    "to": [message.recipient_email],
                    "subject": message.subject,
                    "html": message.html_body,
                    "text": message.text_body,
                },
                {"idempotency_key": idempotency_key},
            )
        except ResendError as exc:
            raise _classify_resend_error(exc) from exc
        except TimeoutError as exc:
            raise InviteDeliveryRetryableError(
                "Resend invite delivery timed out"
            ) from exc
        except Exception as exc:
            raise InviteDeliveryRetryableError(
                f"Resend invite delivery unavailable: {exc}"
            ) from exc

        provider_message_id = (
            response.get("id") if isinstance(response, dict) else None
        )
        if not isinstance(provider_message_id, str) or not provider_message_id.strip():
            raise InviteDeliveryRetryableError(
                "Resend invite delivery response did not include a message id"
            )
        return InviteDeliveryResult(provider_message_id=provider_message_id.strip())


class SesInviteTransport:
    def __init__(self, *, client: Any | None = None) -> None:
        self._client = client

    def send(
        self,
        config: InviteDeliveryConfig,
        message: InviteMessage,
        *,
        idempotency_key: str,
    ) -> InviteDeliveryResult:
        del idempotency_key  # SESv2 SendEmail has no provider idempotency token.
        try:
            client = self._client or _ses_client(config)
            response = _send_past_throttle(
                client.send_email,
                FromEmailAddress=config.from_email,
                Destination={"ToAddresses": [message.recipient_email]},
                Content={
                    "Simple": {
                        "Subject": {
                            "Data": message.subject,
                            "Charset": "UTF-8",
                        },
                        "Body": {
                            "Html": {
                                "Data": message.html_body,
                                "Charset": "UTF-8",
                            },
                            "Text": {
                                "Data": message.text_body,
                                "Charset": "UTF-8",
                            },
                        },
                    }
                },
            )
        except ClientError as exc:
            raise _classify_ses_error(exc) from exc
        except (NoCredentialsError, PartialCredentialsError) as exc:
            raise InviteDeliveryConfigError(
                f"SES invite delivery credentials unavailable: {type(exc).__name__}"
            ) from exc
        except BotoCoreError as exc:
            raise InviteDeliveryRetryableError(
                f"SES invite delivery unavailable: {type(exc).__name__}"
            ) from exc

        provider_message_id = (
            response.get("MessageId") if isinstance(response, dict) else None
        )
        if not isinstance(provider_message_id, str) or not provider_message_id.strip():
            raise InviteDeliveryRetryableError(
                "SES invite delivery response did not include a message id"
            )
        return InviteDeliveryResult(provider_message_id=provider_message_id.strip())


_SES_THROTTLE_CODES = frozenset({"TooManyRequestsException", "ThrottlingException", "Throttling"})


def _send_past_throttle(send: Callable[..., Any], **request: Any) -> Any:
    # SES refused a throttled request, so a second send cannot duplicate the message.
    for attempt in range(2):
        try:
            return send(**request)
        except ClientError as exc:
            if exc.response["Error"]["Code"] not in _SES_THROTTLE_CODES:
                raise
        time.sleep(random.uniform(0, 2 ** attempt))
    return send(**request)


def _ses_client(config: InviteDeliveryConfig) -> Any:
    import boto3
    from botocore.config import Config

    # The default waits 60 s three times in a worker slot. SES has no idempotency token, so each
    # botocore retry after a read timeout can send the message again. The job owns that retry.
    client_config = Config(connect_timeout=3, read_timeout=10, retries={"total_max_attempts": 1})
    return boto3.client("sesv2", region_name=config.ses_region, config=client_config)


def _classify_ses_error(exc: ClientError) -> InviteDeliveryError:
    response = exc.response if isinstance(exc.response, dict) else {}
    error = response.get("Error") if isinstance(response.get("Error"), dict) else {}
    metadata = (
        response.get("ResponseMetadata")
        if isinstance(response.get("ResponseMetadata"), dict)
        else {}
    )
    provider_error_type = str(error.get("Code") or "unknown")
    raw_status = metadata.get("HTTPStatusCode")
    provider_status = int(raw_status) if isinstance(raw_status, int) else None
    detail = (
        f"SES invite delivery {provider_error_type}"
        f"{f' (HTTP {provider_status})' if provider_status is not None else ''}"
    )

    if provider_status in {401, 403} or provider_error_type in {
        "AccessDeniedException",
        "AccountSuspendedException",
        "SendingPausedException",
    }:
        return InviteDeliveryConfigError(
            detail,
            provider_status=provider_status,
            provider_error_type=provider_error_type,
        )
    if provider_status == 429 or provider_error_type in _SES_THROTTLE_CODES or (
        provider_status is not None and provider_status >= 500
    ):
        return InviteDeliveryRetryableError(
            detail,
            provider_status=provider_status,
            provider_error_type=provider_error_type,
        )
    return InviteDeliveryPermanentError(
        detail,
        provider_status=provider_status,
        provider_error_type=provider_error_type,
    )


def _provider_status(exc: ResendError) -> int | None:
    try:
        return int(exc.code)
    except (TypeError, ValueError):
        return None


def _classify_resend_error(exc: ResendError) -> InviteDeliveryError:
    provider_status = _provider_status(exc)
    provider_error_type = str(exc.error_type or "unknown")
    detail = (
        f"Resend invite delivery {provider_error_type}"
        f"{f' (HTTP {provider_status})' if provider_status is not None else ''}"
    )

    if provider_status in {401, 403}:
        return InviteDeliveryConfigError(
            detail,
            provider_status=provider_status,
            provider_error_type=provider_error_type,
        )
    if provider_status == 409:
        if provider_error_type == "concurrent_idempotent_requests":
            return InviteDeliveryRetryableError(
                detail,
                provider_status=provider_status,
                provider_error_type=provider_error_type,
                error_class="idempotency_concurrent",
            )
        return InviteDeliveryIdempotencyConflictError(
            detail,
            provider_status=provider_status,
            provider_error_type=provider_error_type,
        )
    if provider_status == 429 or (
        provider_status is not None and provider_status >= 500
    ):
        return InviteDeliveryRetryableError(
            detail,
            provider_status=provider_status,
            provider_error_type=provider_error_type,
        )
    return InviteDeliveryPermanentError(
        detail,
        provider_status=provider_status,
        provider_error_type=provider_error_type,
    )


def _format_expiry(expires_at: datetime) -> str:
    return (
        f"{expires_at.strftime('%B')} {expires_at.day}, {expires_at.year} at "
        f"{expires_at.strftime('%I:%M %p').lstrip('0')} UTC"
    )


def build_invite_message(
    *,
    config: InviteDeliveryConfig,
    participant_label: str,
    participant_email: str,
    relative_start_url: str,
    organization_name: str,
    expires_at: datetime,
) -> InviteMessage:
    if not relative_start_url.startswith("/"):
        raise InviteDeliveryConfigError("assessment invite start URL must be relative to AIW_APP_BASE_URL")
    launch_url = f"{config.app_base_url}{relative_start_url}"
    rendered = render_email_template(
        "assessment_invite",
        {
            "participant_label": participant_label.strip(),
            "launch_url": launch_url,
            "expiry": _format_expiry(expires_at),
            "org_name": organization_name.strip(),
            "product_name": PRODUCT_NAME,
        },
    )
    return InviteMessage(
        recipient_email=participant_email,
        subject=ASSESSMENT_INVITE_SUBJECT,
        html_body=rendered.html,
        text_body=rendered.text,
    )


def build_org_invite_message(
    *,
    config: InviteDeliveryConfig,
    staff_label: str,
    recipient_email: str,
    relative_accept_url: str,
    organization_name: str,
    expires_at: datetime,
) -> InviteMessage:
    if not relative_accept_url.startswith("/invites/accept?token="):
        # COPY? Provisional operator-facing org-invite URL detail.
        raise InviteDeliveryConfigError(
            "organization invite accept URL must use /invites/accept?token="
        )
    accept_url = f"{config.app_base_url}{relative_accept_url}"
    rendered = render_email_template(
        "org_invite",
        {
            "staff_label": staff_label.strip(),
            "accept_url": accept_url,
            "expiry": _format_expiry(expires_at),
            "org_name": organization_name.strip(),
            "product_name": PRODUCT_NAME,
        },
    )
    return InviteMessage(
        recipient_email=recipient_email,
        subject=ORG_INVITE_SUBJECT,
        html_body=rendered.html,
        text_body=rendered.text,
    )


def get_invite_transport(settings: Settings | None = None) -> InviteTransport:
    provider = _email_provider(settings or get_settings())
    if provider == "resend":
        return ResendInviteTransport()
    return SesInviteTransport()
