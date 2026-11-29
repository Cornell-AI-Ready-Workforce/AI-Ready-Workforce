from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select
from svix.webhooks import Webhook

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.email import EmailDeliveryEventModel, EmailDeliveryModel
from app.models.identity import OrgInviteModel
from app.services.email_deliveries import apply_delivery_status


WEBHOOK_SECRET = "whsec_dGVzdC1yZXNlbmQtd2ViaG9vay1zaWduaW5nLXNlY3JldA=="
STATUS_ORDER = (
    "queued",
    "sent",
    "delivery_delayed",
    "delivered",
    "opened",
    "bounced",
    "failed",
    "suppressed",
    "complained",
)
EXPECTED_TRANSITIONS = {
    "queued": (
        "queued",
        "sent",
        "delivery_delayed",
        "delivered",
        "opened",
        "bounced",
        "failed",
        "suppressed",
        "complained",
    ),
    "sent": (
        "sent",
        "sent",
        "delivery_delayed",
        "delivered",
        "opened",
        "bounced",
        "failed",
        "suppressed",
        "complained",
    ),
    "delivery_delayed": (
        "delivery_delayed",
        "delivery_delayed",
        "delivery_delayed",
        "delivered",
        "opened",
        "bounced",
        "failed",
        "suppressed",
        "complained",
    ),
    "delivered": (
        "delivered",
        "delivered",
        "delivered",
        "delivered",
        "opened",
        "bounced",
        "failed",
        "suppressed",
        "complained",
    ),
    "opened": (
        "opened",
        "opened",
        "opened",
        "opened",
        "opened",
        "bounced",
        "failed",
        "suppressed",
        "complained",
    ),
    "bounced": ("bounced",) * 9,
    "failed": ("failed",) * 9,
    "suppressed": ("suppressed",) * 9,
    "complained": ("complained",) * 9,
}


@pytest.fixture(autouse=True)
def _configured_webhook_secret():
    settings = get_settings()
    previous = settings.resend_webhook_secret
    settings.resend_webhook_secret = WEBHOOK_SECRET
    try:
        yield
    finally:
        settings.resend_webhook_secret = previous


def _seed_delivery(
    *,
    status: str = "sent",
    provider_message_id: str | None = None,
    tenant_id: str = "tenant_a",
) -> EmailDeliveryModel:
    now = datetime.now(timezone.utc)
    invite_id = str(uuid4())
    delivery_id = str(uuid4())
    provider_id = provider_message_id or f"email_{uuid4().hex}"
    invite = OrgInviteModel(
        id=invite_id,
        organization_id=tenant_id,
        email="staff@example.test",
        role="hiring_specialist",
        status="pending",
        invite_token_hash="0" * 64,
        invited_by_user_id="admin_1",
        created_at=now,
        updated_at=now,
        accepted_by_user_id=None,
        accepted_at=None,
        revoked_at=None,
    )
    delivery = EmailDeliveryModel(
        id=delivery_id,
        tenant_id=tenant_id,
        kind="org_invite",
        assessment_participant_id=None,
        org_invite_id=invite_id,
        recipient_email="staff@example.test",
        subject="Staff invitation",
        html_body="<p>Invitation</p>",
        text_body="Invitation",
        status=status,
        provider_message_id=provider_id,
        idempotency_key=f"org_invite/{delivery_id}",
        job_id=None,
        reserved_token_hash="0" * 64,
        reserved_token_expires_at=now + timedelta(days=7),
        attempts=1,
        last_error_class=None,
        last_error_detail=None,
        queued_at=now,
        sent_at=now if status != "queued" else None,
        delivered_at=now if status in {"delivered", "opened"} else None,
        created_at=now,
        updated_at=now,
    )
    with SessionLocal() as db:
        db.add(invite)
        db.flush()
        db.add(delivery)
        db.commit()
        db.refresh(delivery)
        db.expunge(delivery)
    return delivery


def _signed_webhook(
    *,
    svix_id: str,
    event_type: str,
    provider_message_id: str,
    created_at: datetime | None = None,
) -> tuple[bytes, dict[str, str]]:
    occurred_at = created_at or datetime.now(timezone.utc)
    body = json.dumps(
        {
            "type": event_type,
            "created_at": occurred_at.isoformat().replace("+00:00", "Z"),
            "data": {"email_id": provider_message_id},
        },
        separators=(",", ":"),
    ).encode()
    signed_at = datetime.now(timezone.utc)
    signature = Webhook(WEBHOOK_SECRET).sign(
        svix_id,
        signed_at,
        body.decode(),
    )
    return body, {
        "svix-id": svix_id,
        "svix-timestamp": str(int(signed_at.timestamp())),
        "svix-signature": signature,
        "content-type": "application/json",
    }


def _delivery_status(delivery_id: str) -> str:
    with SessionLocal() as db:
        row = db.get(EmailDeliveryModel, delivery_id)
        assert row is not None
        return row.status


def _event_count(*, delivery_id: str | None = None) -> int:
    with SessionLocal() as db:
        query = select(func.count()).select_from(EmailDeliveryEventModel)
        if delivery_id is not None:
            query = query.where(EmailDeliveryEventModel.delivery_id == delivery_id)
        return int(db.scalar(query) or 0)


def test_invalid_svix_signature_is_explicit_401(client) -> None:
    delivery = _seed_delivery()
    body, headers = _signed_webhook(
        svix_id="msg_invalid_signature",
        event_type="email.delivered",
        provider_message_id=str(delivery.provider_message_id),
    )

    response = client.post(
        "/v1/webhooks/resend",
        content=body + b" ",
        headers=headers,
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid Resend webhook signature"
    assert _delivery_status(delivery.id) == "sent"
    assert _event_count() == 0


def test_missing_webhook_secret_is_explicit_503(client, caplog) -> None:
    settings = get_settings()
    settings.resend_webhook_secret = None

    with caplog.at_level("ERROR", logger="aiw.email_webhooks"):
        response = client.post("/v1/webhooks/resend", content=b"{}")

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Resend webhook verification is not configured"
    )
    assert "AIW_RESEND_WEBHOOK_SECRET" in caplog.text


def test_malformed_webhook_secret_is_explicit_503(client, caplog) -> None:
    settings = get_settings()
    settings.resend_webhook_secret = "whsec_%%%"

    with caplog.at_level("ERROR", logger="aiw.email_webhooks"):
        response = client.post("/v1/webhooks/resend", content=b"{}")

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Resend webhook verification is misconfigured"
    )
    assert "AIW_RESEND_WEBHOOK_SECRET" in caplog.text


def test_malformed_verified_payload_is_explicit_422(client) -> None:
    signed_at = datetime.now(timezone.utc)
    body = json.dumps(
        {
            "type": "email.delivered",
            "created_at": signed_at.isoformat().replace("+00:00", "Z"),
            "data": {},
        },
        separators=(",", ":"),
    )
    signature = Webhook(WEBHOOK_SECRET).sign(
        "msg_malformed",
        signed_at,
        body,
    )

    response = client.post(
        "/v1/webhooks/resend",
        content=body,
        headers={
            "svix-id": "msg_malformed",
            "svix-timestamp": str(int(signed_at.timestamp())),
            "svix-signature": signature,
            "content-type": "application/json",
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"] == (
        "Malformed Resend webhook payload: data.email_id is required"
    )
    assert _event_count() == 0


def test_signature_valid_but_non_json_body_is_explicit_422(client) -> None:
    # svix 2.x no longer parses JSON inside Webhook.verify(); the endpoint
    # decodes the verified raw body itself, so a signature-valid non-JSON body
    # must surface as the endpoint's explicit invalid-JSON 422.
    signed_at = datetime.now(timezone.utc)
    body = "this is not json"
    signature = Webhook(WEBHOOK_SECRET).sign(
        "msg_not_json",
        signed_at,
        body,
    )

    response = client.post(
        "/v1/webhooks/resend",
        content=body,
        headers={
            "svix-id": "msg_not_json",
            "svix-timestamp": str(int(signed_at.timestamp())),
            "svix-signature": signature,
            "content-type": "application/json",
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"] == (
        "Malformed Resend webhook payload: invalid JSON"
    )
    assert _event_count() == 0


def test_signature_valid_utf16_body_is_explicit_422(client) -> None:
    # svix 1.x decoded the verified body as UTF-8 before json.loads, so a
    # UTF-16-encoded body became a NUL-interleaved string that failed to parse
    # (422). json.loads on raw bytes instead auto-detects UTF-16 and would
    # accept it, so the endpoint must decode UTF-8 itself to preserve the 422.
    delivery = _seed_delivery()
    signed_at = datetime.now(timezone.utc)
    raw_body = json.dumps(
        {
            "type": "email.delivered",
            "created_at": signed_at.isoformat().replace("+00:00", "Z"),
            "data": {"email_id": str(delivery.provider_message_id)},
        },
        separators=(",", ":"),
    ).encode("utf-16-le")
    signature = Webhook(WEBHOOK_SECRET).sign(
        "msg_utf16",
        signed_at,
        raw_body.decode(),
    )

    response = client.post(
        "/v1/webhooks/resend",
        content=raw_body,
        headers={
            "svix-id": "msg_utf16",
            "svix-timestamp": str(int(signed_at.timestamp())),
            "svix-signature": signature,
            "content-type": "application/json",
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"] == (
        "Malformed Resend webhook payload: invalid JSON"
    )
    assert _delivery_status(delivery.id) == "sent"
    assert _event_count() == 0


def test_unsupported_verified_event_type_logs_and_acknowledges(
    client,
    caplog,
) -> None:
    body, headers = _signed_webhook(
        svix_id="msg_unsupported",
        event_type="email.sent",
        provider_message_id="email_unsupported",
    )

    with caplog.at_level("INFO", logger="aiw.email_webhooks"):
        response = client.post(
            "/v1/webhooks/resend",
            content=body,
            headers=headers,
        )

    assert response.status_code == 200
    assert _event_count() == 0
    assert '"event": "unsupported_event_type"' in caplog.text
    assert '"event_type": "email.sent"' in caplog.text


def test_unsupported_contact_event_without_email_id_logs_and_acknowledges(
    client,
    caplog,
) -> None:
    signed_at = datetime.now(timezone.utc)
    body = json.dumps(
        {
            "type": "contact.created",
            "created_at": signed_at.isoformat().replace("+00:00", "Z"),
            "data": {"id": "contact_123"},
        },
        separators=(",", ":"),
    )
    signature = Webhook(WEBHOOK_SECRET).sign(
        "msg_contact_created",
        signed_at,
        body,
    )

    with caplog.at_level("INFO", logger="aiw.email_webhooks"):
        response = client.post(
            "/v1/webhooks/resend",
            content=body,
            headers={
                "svix-id": "msg_contact_created",
                "svix-timestamp": str(int(signed_at.timestamp())),
                "svix-signature": signature,
                "content-type": "application/json",
            },
        )

    assert response.status_code == 200
    assert _event_count() == 0
    assert '"event": "unsupported_event_type"' in caplog.text
    assert '"event_type": "contact.created"' in caplog.text


@pytest.mark.parametrize(
    ("event_type", "expected_status"),
    (
        ("email.delivered", "delivered"),
        ("email.delivery_delayed", "delivery_delayed"),
        ("email.bounced", "bounced"),
        ("email.failed", "failed"),
        ("email.suppressed", "suppressed"),
        ("email.opened", "opened"),
        ("email.complained", "complained"),
    ),
)
def test_resend_event_matrix_transitions_delivery(
    client,
    event_type: str,
    expected_status: str,
) -> None:
    delivery = _seed_delivery()
    svix_id = f"msg_{expected_status}"
    body, headers = _signed_webhook(
        svix_id=svix_id,
        event_type=event_type,
        provider_message_id=str(delivery.provider_message_id),
    )

    response = client.post("/v1/webhooks/resend", content=body, headers=headers)

    assert response.status_code == 200
    assert _delivery_status(delivery.id) == expected_status
    with SessionLocal() as db:
        event = db.scalar(
            select(EmailDeliveryEventModel).where(
                EmailDeliveryEventModel.svix_id == svix_id
            )
        )
        assert event is not None
        assert event.delivery_id == delivery.id
        assert event.tenant_id == delivery.tenant_id
        assert event.event_type == event_type
        assert event.payload["data"]["email_id"] == delivery.provider_message_id


def test_replayed_svix_id_is_processed_once(client) -> None:
    delivery = _seed_delivery()
    body, headers = _signed_webhook(
        svix_id="msg_replay",
        event_type="email.delivered",
        provider_message_id=str(delivery.provider_message_id),
    )

    first = client.post("/v1/webhooks/resend", content=body, headers=headers)
    replay = client.post("/v1/webhooks/resend", content=body, headers=headers)

    assert first.status_code == replay.status_code == 200
    assert _delivery_status(delivery.id) == "delivered"
    assert _event_count(delivery_id=delivery.id) == 1


def test_late_benign_event_does_not_overwrite_terminal_status(client) -> None:
    delivery = _seed_delivery()
    bounced_body, bounced_headers = _signed_webhook(
        svix_id="msg_bounced_first",
        event_type="email.bounced",
        provider_message_id=str(delivery.provider_message_id),
    )
    opened_body, opened_headers = _signed_webhook(
        svix_id="msg_opened_late",
        event_type="email.opened",
        provider_message_id=str(delivery.provider_message_id),
    )

    assert (
        client.post(
            "/v1/webhooks/resend",
            content=bounced_body,
            headers=bounced_headers,
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/v1/webhooks/resend",
            content=opened_body,
            headers=opened_headers,
        ).status_code
        == 200
    )

    assert _delivery_status(delivery.id) == "bounced"
    assert _event_count(delivery_id=delivery.id) == 2


def test_unknown_provider_message_id_is_not_acknowledged(
    client,
    caplog,
) -> None:
    body, headers = _signed_webhook(
        svix_id="msg_unknown",
        event_type="email.delivered",
        provider_message_id="email_unknown",
    )

    with caplog.at_level("INFO", logger="aiw.email_webhooks"):
        response = client.post(
            "/v1/webhooks/resend",
            content=body,
            headers=headers,
        )

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Resend delivery event could not be matched yet."
    )
    assert _event_count() == 0
    assert '"event": "unknown_provider_message_id"' in caplog.text
    assert '"provider_message_id": "email_unknown"' in caplog.text
    assert '"tenant_lookup_plane": "shared"' in caplog.text


def test_verified_event_is_processed_before_acknowledgement(
    client,
    monkeypatch,
) -> None:
    delivery = _seed_delivery()
    body, headers = _signed_webhook(
        svix_id="msg_background",
        event_type="email.delivered",
        provider_message_id=str(delivery.provider_message_id),
    )
    scheduled: list[tuple[object, tuple[object, ...], dict[str, object]]] = []

    def _capture_task(self, function, *args, **kwargs) -> None:
        scheduled.append((function, args, kwargs))

    monkeypatch.setattr(
        "fastapi.BackgroundTasks.add_task",
        _capture_task,
    )

    response = client.post("/v1/webhooks/resend", content=body, headers=headers)

    assert response.status_code == 200
    assert _delivery_status(delivery.id) == "delivered"
    with SessionLocal() as db:
        event = db.scalar(
            select(EmailDeliveryEventModel).where(
                EmailDeliveryEventModel.svix_id == "msg_background"
            )
        )
        assert event is not None
        assert event.delivery_id == delivery.id
        assert event.event_type == "email.delivered"
    assert scheduled == []
    assert _event_count(delivery_id=delivery.id) == 1


def test_transition_failure_is_not_acknowledged_after_event_persistence(
    client,
    monkeypatch,
) -> None:
    delivery = _seed_delivery()
    body, headers = _signed_webhook(
        svix_id="msg_transition_failure",
        event_type="email.delivered",
        provider_message_id=str(delivery.provider_message_id),
    )

    def _fail_transition(_event) -> None:
        raise RuntimeError("tenant plane unavailable")

    monkeypatch.setattr(
        "app.api.v1.endpoints.webhooks.process_resend_webhook_event",
        _fail_transition,
    )

    with TestClient(
        client.app,
        raise_server_exceptions=False,
    ) as failure_client:
        response = failure_client.post(
            "/v1/webhooks/resend",
            content=body,
            headers=headers,
        )

    assert response.status_code >= 500
    assert _delivery_status(delivery.id) == "sent"
    assert _event_count(delivery_id=delivery.id) == 1


def test_persistence_failure_is_not_acknowledged(
    client,
    monkeypatch,
) -> None:
    body, headers = _signed_webhook(
        svix_id="msg_persist_failure",
        event_type="email.delivered",
        provider_message_id="email_persist_failure",
    )

    def _fail_persist(_event) -> None:
        raise RuntimeError("tenant plane unavailable")

    monkeypatch.setattr(
        "app.api.v1.endpoints.webhooks.persist_resend_webhook_event",
        _fail_persist,
    )

    with TestClient(
        client.app,
        raise_server_exceptions=False,
    ) as failure_client:
        response = failure_client.post(
            "/v1/webhooks/resend",
            content=body,
            headers=headers,
        )

    assert response.status_code >= 500


@pytest.mark.parametrize("current_status", STATUS_ORDER)
def test_email_delivery_transition_matrix_is_terminal_safe(
    current_status: str,
) -> None:
    occurred_at = datetime.now(timezone.utc)
    expected_row = EXPECTED_TRANSITIONS[current_status]

    for incoming_status, expected_status in zip(
        STATUS_ORDER,
        expected_row,
        strict=True,
    ):
        row = SimpleNamespace(
            status=current_status,
            sent_at=None,
            delivered_at=None,
            updated_at=occurred_at - timedelta(days=1),
        )

        apply_delivery_status(
            row,
            incoming_status,
            occurred_at=occurred_at,
        )

        assert row.status == expected_status
