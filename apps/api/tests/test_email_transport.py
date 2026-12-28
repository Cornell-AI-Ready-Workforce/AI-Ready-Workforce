from __future__ import annotations

from copy import deepcopy
from typing import Any
from uuid import uuid4

import boto3
from botocore.exceptions import NoCredentialsError
from botocore.stub import Stubber
import pytest
from resend.exceptions import ResendError

from app.core.config import Settings
from app.services.assessment_invites import (
    InviteDeliveryConfig,
    InviteDeliveryConfigError,
    InviteDeliveryIdempotencyConflictError,
    InviteDeliveryPermanentError,
    InviteDeliveryRetryableError,
    InviteMessage,
    ResendInviteTransport,
    SesInviteTransport,
    get_invite_transport,
)


class _RecordingSDKSender:
    def __init__(
        self,
        *,
        result: dict[str, str] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.result = result or {"id": "email_123"}
        self.error = error
        self.calls: list[tuple[dict[str, Any], dict[str, Any]]] = []

    def __call__(
        self,
        params: dict[str, Any],
        options: dict[str, Any],
    ) -> dict[str, str]:
        self.calls.append((deepcopy(params), deepcopy(options)))
        if self.error is not None:
            raise self.error
        return self.result


def _config() -> InviteDeliveryConfig:
    return InviteDeliveryConfig(
        api_key="re_test_key",
        from_email="AI-Ready Workforce <invites@example.test>",
        app_base_url="https://workforce.example.test",
    )


def _message() -> InviteMessage:
    return InviteMessage(
        recipient_email="candidate.one@example.test",
        subject="Assessment invitation",
        html_body="<p>Open the assessment.</p>",
        text_body="Open the assessment.",
    )


def _provider_error(status_code: int, error_type: str) -> ResendError:
    return ResendError(
        code=status_code,
        error_type=error_type,
        message=f"provider error {error_type}",
        suggested_action="follow the provider guidance",
    )


def test_resend_sdk_transport_sends_both_parts_and_idempotency_key() -> None:
    sender = _RecordingSDKSender()
    transport = ResendInviteTransport(sender=sender)
    delivery_id = uuid4()

    result = transport.send(
        _config(),
        _message(),
        idempotency_key=f"assessment_invite/{delivery_id}",
    )

    assert result.provider_message_id == "email_123"
    assert sender.calls == [
        (
            {
                "from": "AI-Ready Workforce <invites@example.test>",
                "to": ["candidate.one@example.test"],
                "subject": "Assessment invitation",
                "html": "<p>Open the assessment.</p>",
                "text": "Open the assessment.",
            },
            {"idempotency_key": f"assessment_invite/{delivery_id}"},
        )
    ]


@pytest.mark.parametrize(
    ("provider_error", "expected_type", "retryable", "error_class"),
    [
        (
            _provider_error(400, "validation_error"),
            InviteDeliveryPermanentError,
            False,
            "permanent",
        ),
        (
            _provider_error(422, "invalid_from_address"),
            InviteDeliveryPermanentError,
            False,
            "permanent",
        ),
        (
            _provider_error(401, "missing_api_key"),
            InviteDeliveryConfigError,
            False,
            "config",
        ),
        (
            _provider_error(403, "invalid_api_key"),
            InviteDeliveryConfigError,
            False,
            "config",
        ),
        (
            _provider_error(429, "rate_limit_exceeded"),
            InviteDeliveryRetryableError,
            True,
            "retryable",
        ),
        (
            _provider_error(500, "application_error"),
            InviteDeliveryRetryableError,
            True,
            "retryable",
        ),
        (
            _provider_error(409, "concurrent_idempotent_requests"),
            InviteDeliveryRetryableError,
            True,
            "idempotency_concurrent",
        ),
        (
            _provider_error(409, "invalid_idempotent_request"),
            InviteDeliveryIdempotencyConflictError,
            False,
            "idempotency_conflict",
        ),
    ],
)
def test_resend_error_taxonomy_is_typed(
    provider_error: ResendError,
    expected_type: type[Exception],
    retryable: bool,
    error_class: str,
) -> None:
    transport = ResendInviteTransport(
        sender=_RecordingSDKSender(error=provider_error)
    )

    with pytest.raises(expected_type) as raised:
        transport.send(
            _config(),
            _message(),
            idempotency_key=f"assessment_invite/{uuid4()}",
        )

    assert raised.value.retryable is retryable
    assert raised.value.error_class == error_class
    assert raised.value.provider_status == int(provider_error.code)
    assert provider_error.error_type in str(raised.value)
    assert provider_error.message not in str(raised.value)


def _provider_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "email_provider": "resend",
        "resend_api_key": "re_test_key",
        "email_from": "AI-Ready Workforce <invites@example.test>",
        "app_base_url": "https://workforce.example.test",
    }
    values.update(overrides)
    return Settings(**values)


@pytest.mark.parametrize(
    ("provider", "expected_type"),
    [
        ("resend", ResendInviteTransport),
        ("ses", SesInviteTransport),
    ],
)
def test_email_provider_selects_exactly_one_transport(
    provider: str,
    expected_type: type,
) -> None:
    settings = _provider_settings(
        email_provider=provider,
        resend_api_key=None if provider == "ses" else "re_test_key",
        ses_region="us-east-1" if provider == "ses" else None,
    )

    config = InviteDeliveryConfig.from_settings(settings)

    assert config.provider == provider
    assert isinstance(get_invite_transport(settings), expected_type)


@pytest.mark.parametrize(
    ("overrides", "expected_detail"),
    [
        ({"email_provider": None}, "AIW_EMAIL_PROVIDER is not configured"),
        (
            {"email_provider": "mailgun"},
            "AIW_EMAIL_PROVIDER must be one of: resend, ses",
        ),
        (
            {"email_provider": "resend", "resend_api_key": None},
            "AIW_RESEND_API_KEY is not configured",
        ),
        (
            {
                "email_provider": "ses",
                "resend_api_key": None,
                "ses_region": None,
            },
            "AIW_SES_REGION is not configured",
        ),
    ],
)
def test_email_provider_configuration_fails_closed(
    overrides: dict[str, Any],
    expected_detail: str,
) -> None:
    with pytest.raises(InviteDeliveryConfigError, match=expected_detail):
        InviteDeliveryConfig.from_settings(_provider_settings(**overrides))


def _ses_config() -> InviteDeliveryConfig:
    return InviteDeliveryConfig(
        api_key=None,
        from_email="AI-Ready Workforce <invites@example.test>",
        app_base_url="https://workforce.example.test",
        provider="ses",
        ses_region="us-east-1",
    )


def test_ses_transport_preserves_resend_message_header_and_content_parity() -> None:
    client = boto3.client(
        "sesv2",
        region_name="us-east-1",
        aws_access_key_id="test-access-key",
        aws_secret_access_key="test-secret-key",
    )
    expected_request = {
        "FromEmailAddress": "AI-Ready Workforce <invites@example.test>",
        "Destination": {"ToAddresses": ["candidate.one@example.test"]},
        "Content": {
            "Simple": {
                "Subject": {"Data": "Assessment invitation", "Charset": "UTF-8"},
                "Body": {
                    "Html": {
                        "Data": "<p>Open the assessment.</p>",
                        "Charset": "UTF-8",
                    },
                    "Text": {"Data": "Open the assessment.", "Charset": "UTF-8"},
                },
            }
        },
    }
    assert "Headers" not in expected_request["Content"]["Simple"]

    with Stubber(client) as stubber:
        stubber.add_response(
            "send_email",
            {"MessageId": "ses-message-123"},
            expected_request,
        )
        result = SesInviteTransport(client=client).send(
            _ses_config(),
            _message(),
            idempotency_key=f"assessment_invite/{uuid4()}",
        )

    assert result.provider_message_id == "ses-message-123"


def _throttled(stubber, *, code="TooManyRequestsException", status=429) -> None:
    stubber.add_client_error(
        "send_email", service_error_code=code, http_status_code=status,
        service_message="candidate.one@example.test exceeded a provider limit")


@pytest.fixture
def ses_stub(monkeypatch):
    monkeypatch.setattr("app.services.assessment_invites.time.sleep", lambda _seconds: None)
    client = boto3.client(
        "sesv2", region_name="us-east-1", aws_access_key_id="test-access-key",
        aws_secret_access_key="test-secret-key")
    with Stubber(client) as stubber:
        yield client, stubber
        stubber.assert_no_pending_responses()


def test_ses_transport_classifies_throttling_without_recipient_pii(ses_stub) -> None:
    client, stubber = ses_stub
    for _ in range(3):
        _throttled(stubber)
    with pytest.raises(InviteDeliveryRetryableError) as raised:
        SesInviteTransport(client=client).send(
            _ses_config(), _message(), idempotency_key=f"assessment_invite/{uuid4()}")

    assert raised.value.provider_status == 429
    assert raised.value.provider_error_type == "TooManyRequestsException"
    assert "candidate.one@example.test" not in str(raised.value)


def test_ses_transport_sends_again_after_a_throttle(ses_stub) -> None:
    client, stubber = ses_stub
    _throttled(stubber)
    _throttled(stubber, code="ThrottlingException", status=400)
    stubber.add_response("send_email", {"MessageId": "ses-message-123"})
    result = SesInviteTransport(client=client).send(
        _ses_config(), _message(), idempotency_key=f"assessment_invite/{uuid4()}")
    assert result.provider_message_id == "ses-message-123"


def test_ses_transport_leaves_a_throttle_with_status_400_to_the_job_retry(ses_stub) -> None:
    client, stubber = ses_stub
    for _ in range(3):
        _throttled(stubber, code="ThrottlingException", status=400)
    with pytest.raises(InviteDeliveryRetryableError):
        SesInviteTransport(client=client).send(
            _ses_config(), _message(), idempotency_key=f"assessment_invite/{uuid4()}")


@pytest.mark.parametrize(
    (
        "provider_error_type",
        "provider_status",
        "expected_type",
        "retryable",
        "error_class",
    ),
    [
        (
            "AccessDeniedException",
            403,
            InviteDeliveryConfigError,
            False,
            "config",
        ),
        (
            "ServiceUnavailable",
            500,
            InviteDeliveryRetryableError,
            True,
            "retryable",
        ),
        (
            "MessageRejected",
            400,
            InviteDeliveryPermanentError,
            False,
            "permanent",
        ),
        (
            "AccountSuspendedException",
            400,
            InviteDeliveryConfigError,
            False,
            "config",
        ),
        (
            "SendingPausedException",
            400,
            InviteDeliveryConfigError,
            False,
            "config",
        ),
    ],
)
def test_ses_error_taxonomy_is_typed_without_service_message_leakage(
    provider_error_type: str,
    provider_status: int,
    expected_type: type[Exception],
    retryable: bool,
    error_class: str,
) -> None:
    client = boto3.client(
        "sesv2",
        region_name="us-east-1",
        aws_access_key_id="test-access-key",
        aws_secret_access_key="test-secret-key",
    )
    service_message = (
        "SES rejected candidate.one@example.test for a provider-only reason"
    )
    with Stubber(client) as stubber:
        stubber.add_client_error(
            "send_email",
            service_error_code=provider_error_type,
            service_message=service_message,
            http_status_code=provider_status,
        )
        with pytest.raises(expected_type) as raised:
            SesInviteTransport(client=client).send(
                _ses_config(),
                _message(),
                idempotency_key=f"assessment_invite/{uuid4()}",
            )

    assert raised.value.retryable is retryable
    assert raised.value.error_class == error_class
    assert raised.value.provider_status == provider_status
    assert raised.value.provider_error_type == provider_error_type
    assert service_message not in str(raised.value)
    assert "candidate.one@example.test" not in str(raised.value)


def test_ses_missing_credentials_is_a_non_retryable_config_error() -> None:
    class _NoCredentialsClient:
        def send_email(self, **_kwargs: Any) -> dict[str, str]:
            raise NoCredentialsError

    with pytest.raises(InviteDeliveryConfigError) as raised:
        SesInviteTransport(client=_NoCredentialsClient()).send(
            _ses_config(),
            _message(),
            idempotency_key=f"assessment_invite/{uuid4()}",
        )

    assert raised.value.retryable is False
    assert raised.value.error_class == "config"
    assert raised.value.provider_status is None
    assert raised.value.provider_error_type is None
    assert "candidate.one@example.test" not in str(raised.value)
