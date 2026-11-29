from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging

import pytest
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from tests_tenancy_postgres.staff_identity import provisioned_access_token
from app.services.email_readiness import get_email_delivery_readiness
from app.repositories.store import store
from app.services.workers import touch_worker_heartbeat


WEBHOOK_SECRET = (
    "whsec_dGVzdC1yZXNlbmQtd2ViaG9vay1zaWduaW5nLXNlY3JldA=="
)
PUBLIC_UNAVAILABLE_DETAIL = (
    "Email delivery is currently unavailable. "
    "Check the email delivery configuration and retry."
)


def _configure_transport(monkeypatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "resend_api_key", "re_test_key")
    monkeypatch.setattr(
        settings,
        "email_from",
        "AI-Ready Workforce <invites@example.test>",
    )
    monkeypatch.setattr(
        settings,
        "app_base_url",
        "https://workforce.example.test",
    )


def test_email_readiness_reports_unconfigured_without_leaking_configuration(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "resend_api_key", None)
    monkeypatch.setattr(settings, "email_from", None)
    monkeypatch.setattr(settings, "app_base_url", None)
    monkeypatch.setattr(settings, "resend_webhook_secret", None)
    touch_worker_heartbeat("worker-ready")
    request_id = "opt-009-readiness-unconfigured"

    response = client.get(
        "/v1/meta/email-readiness",
        headers={**admin_headers, "X-Request-ID": request_id},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload == {
        "status": "unconfigured",
        "checks": {
            "transport": "unavailable",
            "webhook": "unavailable",
            "worker": "ready",
        },
        "request_id": request_id,
        "checked_at": payload["checked_at"],
    }
    checked_at = datetime.fromisoformat(payload["checked_at"])
    assert checked_at.tzinfo is not None
    assert abs(
        (datetime.now(timezone.utc) - checked_at).total_seconds()
    ) < 5
    rendered = response.text.lower()
    assert "resend" not in rendered
    assert "aiw_" not in rendered
    assert "api_key" not in rendered


def test_email_readiness_treats_malformed_transport_url_as_unconfigured(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    _configure_transport(monkeypatch)
    monkeypatch.setattr(
        get_settings(),
        "app_base_url",
        "http://[invalid",
    )
    request_id = "opt-009-readiness-malformed-url"

    with caplog.at_level(logging.ERROR, logger="aiw.email_delivery"):
        response = client.get(
            "/v1/meta/email-readiness",
            headers={**admin_headers, "X-Request-ID": request_id},
        )

    assert response.status_code == 200
    assert response.json()["status"] == "unconfigured"
    assert response.json()["checks"]["transport"] == "unavailable"
    assert "Invalid IPv6 URL" not in response.text
    assert '"error_detail": "error_class=InviteDeliveryConfigError; email_check=AIW_APP_BASE_URL_invalid"' in caplog.text
    assert request_id in caplog.text


@pytest.mark.parametrize(
    "sender",
    [
        "not-an-address",
        "AI-Ready Workforce <invites@example.test> trailing",
    ],
)
def test_email_readiness_treats_malformed_sender_as_unconfigured(
    client,
    admin_headers,
    monkeypatch,
    caplog,
    sender: str,
) -> None:
    _configure_transport(monkeypatch)
    monkeypatch.setattr(
        get_settings(),
        "email_from",
        sender,
    )
    request_id = "opt-009-readiness-malformed-sender"

    with caplog.at_level(logging.ERROR, logger="aiw.email_delivery"):
        response = client.get(
            "/v1/meta/email-readiness",
            headers={**admin_headers, "X-Request-ID": request_id},
        )

    assert response.status_code == 200
    assert response.json()["status"] == "unconfigured"
    assert response.json()["checks"]["transport"] == "unavailable"
    assert "AIW_EMAIL_FROM" not in response.text
    assert '"error_detail": "error_class=InviteDeliveryConfigError; email_check=AIW_EMAIL_FROM_invalid"' in caplog.text
    assert request_id in caplog.text


def test_email_readiness_accepts_idn_sender(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _configure_transport(monkeypatch)
    monkeypatch.setattr(
        get_settings(),
        "email_from",
        "AI-Ready Workforce <invites@例子.测试>",
    )

    response = client.get(
        "/v1/meta/email-readiness",
        headers=admin_headers,
    )

    assert response.status_code == 200
    assert response.json()["checks"]["transport"] == "ready"


def test_email_readiness_requires_valid_invite_token_signing_material(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    _configure_transport(monkeypatch)
    settings = get_settings()
    monkeypatch.setattr(settings, "assessment_token_secret", "not-64-hex")
    monkeypatch.setattr(settings, "resend_webhook_secret", WEBHOOK_SECRET)
    touch_worker_heartbeat("worker-ready")
    request_id = "opt-009-readiness-token-secret"

    with caplog.at_level(logging.ERROR, logger="aiw.email_delivery"):
        response = client.get(
            "/v1/meta/email-readiness",
            headers={**admin_headers, "X-Request-ID": request_id},
        )

    assert response.status_code == 200
    assert response.json()["status"] == "unconfigured"
    assert response.json()["checks"]["transport"] == "unavailable"
    assert "assessment_launch_token_secret_invalid" not in response.text
    assert '"error_detail": "error_class=InviteDeliveryConfigError; email_check=assessment_launch_token_secret_invalid"' in caplog.text
    assert request_id in caplog.text


def test_email_readiness_treats_malformed_webhook_secret_as_degraded(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    _configure_transport(monkeypatch)
    monkeypatch.setattr(
        get_settings(),
        "resend_webhook_secret",
        "whsec_%%%",
    )
    touch_worker_heartbeat("worker-ready")
    request_id = "opt-009-readiness-malformed-webhook"

    with caplog.at_level(logging.ERROR, logger="aiw.email_delivery"):
        response = client.get(
            "/v1/meta/email-readiness",
            headers={**admin_headers, "X-Request-ID": request_id},
        )

    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.json()["checks"]["webhook"] == "unavailable"
    assert "webhook secret may not be empty" not in response.text
    assert '"error_detail": "error_class=EmptyWebhookSecretError; email_check=webhook_secret_invalid"' in caplog.text
    assert request_id in caplog.text


def test_email_readiness_reports_degraded_for_webhook_or_worker(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _configure_transport(monkeypatch)
    settings = get_settings()
    monkeypatch.setattr(settings, "resend_webhook_secret", None)
    touch_worker_heartbeat("worker-ready")

    missing_webhook = client.get(
        "/v1/meta/email-readiness",
        headers=admin_headers,
    )

    assert missing_webhook.status_code == 200
    assert missing_webhook.json()["status"] == "degraded"
    assert missing_webhook.json()["checks"] == {
        "transport": "ready",
        "webhook": "unavailable",
        "worker": "ready",
    }

    monkeypatch.setattr(
        settings,
        "resend_webhook_secret",
        WEBHOOK_SECRET,
    )
    from app.repositories.store import store

    store.worker_heartbeats.clear()
    missing_worker = client.get(
        "/v1/meta/email-readiness",
        headers=admin_headers,
    )

    assert missing_worker.status_code == 200
    assert missing_worker.json()["status"] == "degraded"
    assert missing_worker.json()["checks"] == {
        "transport": "ready",
        "webhook": "ready",
        "worker": "unavailable",
    }


def test_ses_readiness_reports_delivery_events_not_applicable(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    _configure_transport(monkeypatch)
    settings = get_settings()
    monkeypatch.setattr(settings, "email_provider", "ses")
    monkeypatch.setattr(settings, "ses_region", "us-east-1")
    monkeypatch.setattr(settings, "resend_api_key", None)
    monkeypatch.setattr(settings, "resend_webhook_secret", WEBHOOK_SECRET)
    touch_worker_heartbeat("worker-ready")

    with caplog.at_level(logging.ERROR, logger="aiw.email_delivery"):
        response = client.get(
            "/v1/meta/email-readiness",
            headers=admin_headers,
        )

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"
    assert response.json()["checks"] == {
        "transport": "ready",
        "webhook": "not_applicable",
        "worker": "ready",
    }
    assert response.json()["check_reasons"] == {
        "webhook": "SES delivery-event ingestion is not wired for this provider."
    }
    assert "SES delivery-event ingestion" not in caplog.text


def test_email_readiness_rejects_stale_only_worker_fleet(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _configure_transport(monkeypatch)
    settings = get_settings()
    monkeypatch.setattr(settings, "resend_webhook_secret", WEBHOOK_SECRET)
    store.worker_heartbeats.clear()
    store.worker_heartbeats["worker-stale"] = {
        "worker_id": "worker-stale",
        "last_seen_at": (
            datetime.now(timezone.utc)
            - timedelta(seconds=float(settings.worker_stale_after_seconds) * 2)
        ).isoformat(),
        "last_job_id": None,
    }

    response = client.get(
        "/v1/meta/email-readiness",
        headers=admin_headers,
    )

    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.json()["checks"]["worker"] == "unavailable"


def test_email_readiness_is_healthy_and_never_sends(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _configure_transport(monkeypatch)
    settings = get_settings()
    monkeypatch.setattr(
        settings,
        "resend_webhook_secret",
        WEBHOOK_SECRET,
    )
    touch_worker_heartbeat("worker-ready")

    def _forbid_send(*_args, **_kwargs):
        raise AssertionError("readiness must not send email")

    monkeypatch.setattr(
        "app.services.assessment_invites.ResendInviteTransport.send",
        _forbid_send,
    )

    response = client.get(
        "/v1/meta/email-readiness",
        headers=admin_headers,
    )

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"
    assert response.json()["checks"] == {
        "transport": "ready",
        "webhook": "ready",
        "worker": "ready",
    }


def test_email_readiness_fails_closed_without_isolated_resend_routing(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _configure_transport(monkeypatch)
    settings = get_settings()
    monkeypatch.setattr(settings, "resend_webhook_secret", WEBHOOK_SECRET)
    monkeypatch.setattr(
        "app.services.email_readiness.invite_delivery_webhook_routing_supported",
        lambda _tenant_id, _provider: False,
    )
    touch_worker_heartbeat("worker-ready")

    response = client.get(
        "/v1/meta/email-readiness",
        headers=admin_headers,
    )

    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.json()["checks"] == {
        "transport": "ready",
        "webhook": "unavailable",
        "worker": "ready",
    }
    assert response.json()["check_reasons"] == {
        "webhook": (
            "Resend event routing is unavailable for isolated-data tenants."
        )
    }


def test_email_readiness_is_hiring_staff_only(
    client,
    hiring_specialist_headers,
    candidate_headers,
) -> None:
    developer_token = provisioned_access_token(
        role="developer",
        user_id="developer-1",
        tenant_id="tenant_a",
    ).access_token
    staff_response = client.get(
        "/v1/meta/email-readiness",
        headers=hiring_specialist_headers,
    )
    developer_response = client.get(
        "/v1/meta/email-readiness",
        headers={"Authorization": f"Bearer {developer_token}"},
    )
    candidate_response = client.get(
        "/v1/meta/email-readiness",
        headers=candidate_headers,
    )
    anonymous_response = client.get("/v1/meta/email-readiness")

    assert staff_response.status_code == 200
    assert developer_response.status_code == 403
    assert candidate_response.status_code == 403
    assert anonymous_response.status_code == 401


def test_email_readiness_maps_operational_worker_failure_to_degraded_log(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    _configure_transport(monkeypatch)
    monkeypatch.setattr(
        get_settings(),
        "resend_webhook_secret",
        WEBHOOK_SECRET,
    )
    request_id = "opt-009-readiness-check-failure"

    def _fail_worker_check(_tenant_id: str):
        raise OperationalError(
            "SELECT worker health",
            {},
            RuntimeError("worker database unavailable"),
        )

    monkeypatch.setattr(
        "app.services.email_readiness.get_worker_health",
        _fail_worker_check,
    )
    with caplog.at_level(logging.ERROR, logger="aiw.email_delivery"):
        response = client.get(
            "/v1/meta/email-readiness",
            headers={**admin_headers, "X-Request-ID": request_id},
        )

    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.json()["checks"]["worker"] == "unavailable"
    assert "worker database unavailable" not in response.text
    entries = [
        json.loads(record.getMessage())
        for record in caplog.records
        if '"event": "email_readiness_check_failed"' in record.getMessage()
    ]
    assert len(entries) == 1
    assert entries[0]["check"] == "worker"
    assert entries[0]["event"] == "email_readiness_check_failed"
    assert entries[0]["request_id"] == request_id
    assert entries[0]["tenant_id"] == "tenant_a"
    assert entries[0]["error_detail"] == "error_class=OperationalError; table=unknown; statement=SELECT; sqlstate=unknown"


def test_email_readiness_does_not_hide_programming_failures(
    client,
    monkeypatch,
) -> None:
    _configure_transport(monkeypatch)
    monkeypatch.setattr(
        get_settings(),
        "resend_webhook_secret",
        WEBHOOK_SECRET,
    )

    def _fail_worker_check(_tenant_id: str):
        raise RuntimeError("worker readiness programming defect")

    monkeypatch.setattr(
        "app.services.email_readiness.get_worker_health",
        _fail_worker_check,
    )

    with pytest.raises(
        RuntimeError,
        match="worker readiness programming defect",
    ):
        get_email_delivery_readiness(
            tenant_id="tenant_a",
            request_id="opt-009-programming-defect",
        )


def test_email_readiness_openapi_contract(client) -> None:
    schema = client.get("/openapi.json").json()
    operation = schema["paths"]["/v1/meta/email-readiness"]["get"]
    response_schema = operation["responses"]["200"]["content"][
        "application/json"
    ]["schema"]

    assert response_schema == {
        "$ref": "#/components/schemas/EmailDeliveryReadinessResponse"
    }
    readiness = schema["components"]["schemas"][
        "EmailDeliveryReadinessResponse"
    ]
    assert readiness["properties"]["status"] == {
        "$ref": "#/components/schemas/EmailDeliveryReadinessStatus"
    }
    readiness_status = schema["components"]["schemas"][
        "EmailDeliveryReadinessStatus"
    ]
    assert readiness_status["enum"] == [
        "unconfigured",
        "degraded",
        "healthy",
    ]
    check = schema["components"]["schemas"]["EmailDeliveryReadinessCheck"]
    assert check["enum"] == ["ready", "unavailable", "not_applicable"]
    assert readiness["properties"]["check_reasons"] == {
        "anyOf": [
            {
                "additionalProperties": {"type": "string"},
                "type": "object",
            },
            {"type": "null"},
        ],
        "title": "Check Reasons",
    }

    for path in (
        "/v1/assessment-runs/{run_id}/send-invites",
        "/v1/assessment-participants/{participant_id}/send-invite",
        "/v1/team/invites/{invite_id}/send",
    ):
        error_schema = schema["paths"][path]["post"]["responses"]["503"][
            "content"
        ]["application/json"]["schema"]
        assert error_schema == {
            "$ref": "#/components/schemas/EmailOperatorErrorResponse"
        }
    operator_error = schema["components"]["schemas"][
        "EmailOperatorErrorResponse"
    ]
    assert set(operator_error["required"]) == {
        "detail",
        "error_code",
        "error_detail",
        "request_id",
    }
