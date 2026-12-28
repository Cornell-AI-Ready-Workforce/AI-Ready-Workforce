from __future__ import annotations

import hashlib
import hmac
from types import SimpleNamespace
from uuid import UUID

import pytest

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.email import EmailDeliveryModel
from app.models.identity import OrgInviteModel
from app.services.assessment_launch_tokens import (
    derive_assessment_launch_token,
)
from app.services.assessment_invites import InviteDeliveryPermanentError
from app.services.email_deliveries import (
    _validate_reserved_token,
    begin_delivery_attempt,
)
from app.services.org_invite_tokens import derive_org_invite_token
from app.repositories.store import store


def _create_invite(client, admin_headers, *, email: str = "hash-only@example.test"):
    response = client.post(
        "/v1/team/invites",
        headers=admin_headers,
        json={"email": email, "role": "hiring_specialist"},
    )
    assert response.status_code == 201
    return response.json()


def _configure_email() -> tuple[str | None, str | None, str | None]:
    settings = get_settings()
    previous = (
        settings.resend_api_key,
        settings.email_from,
        settings.app_base_url,
    )
    settings.resend_api_key = "re_test_key"
    settings.email_from = (
        "AI-Ready Workforce <invites@example.test>"
    )
    settings.app_base_url = "https://workforce.example.test"
    return previous


def _restore_email(
    previous: tuple[str | None, str | None, str | None],
) -> None:
    settings = get_settings()
    (
        settings.resend_api_key,
        settings.email_from,
        settings.app_base_url,
    ) = previous


def test_org_invite_create_returns_plaintext_once_and_persists_only_sha256(
    client,
    admin_headers,
) -> None:
    created = _create_invite(client, admin_headers)
    plaintext_token = created["invite_token"]

    with SessionLocal() as db:
        row = db.get(OrgInviteModel, created["invite_id"])
        assert row is not None
        assert row.invite_token_hash == hashlib.sha256(
            plaintext_token.encode("utf-8")
        ).hexdigest()
        assert "invite_token" not in row.__table__.columns
        assert not hasattr(row, "invite_token")

    listed = client.get("/v1/team/invites", headers=admin_headers)
    assert listed.status_code == 200
    listed_invite = next(
        item
        for item in listed.json()["items"]
        if item["invite_id"] == created["invite_id"]
    )
    assert "invite_token" not in listed_invite

    revoked = client.post(
        f"/v1/team/invites/{created['invite_id']}/revoke",
        headers=admin_headers,
    )
    assert revoked.status_code == 200
    assert "invite_token" not in revoked.json()


def test_recreating_pending_org_invite_returns_explicit_conflict(
    client,
    admin_headers,
) -> None:
    first = _create_invite(
        client,
        admin_headers,
        email="rotate-on-create@example.test",
    )
    second = client.post(
        "/v1/team/invites",
        headers=admin_headers,
        json={
            "email": "rotate-on-create@example.test",
            "role": "hiring_specialist",
        },
    )

    assert second.status_code == 409
    assert second.json()["error_code"] == "pending_invite_exists"
    assert second.json()["detail"] == (
        "A pending invite already exists for this email. Use Send invite on "
        "the pending row, or revoke and recreate."
    )
    with SessionLocal() as db:
        row = db.get(OrgInviteModel, first["invite_id"])
        assert row is not None
        assert row.invite_token_hash == hashlib.sha256(
            first["invite_token"].encode("utf-8")
        ).hexdigest()

    stored = store.org_invites[first["invite_id"]]
    store.org_invites[first["invite_id"]] = {
        **stored,
        "expires_at": "2000-01-01T00:00:00+00:00",
    }
    expired_recreate = client.post(
        "/v1/team/invites",
        headers=admin_headers,
        json={
            "email": "rotate-on-create@example.test",
            "role": "hiring_specialist",
        },
    )

    assert expired_recreate.status_code == 201
    assert expired_recreate.json()["invite_id"] == first["invite_id"]
    assert (
        expired_recreate.json()["invite_token"]
        != first["invite_token"]
    )


def test_renewing_expired_invite_uses_the_new_role_and_inviter(
    client,
    admin_headers,
) -> None:
    email = "renewed-role@example.test"
    first = client.post(
        "/v1/team/invites",
        headers=admin_headers,
        json={"email": email, "role": "admin"},
    )
    assert first.status_code == 201
    invite_id = first.json()["invite_id"]
    stored = store.org_invites[invite_id]
    inviter = stored["invited_by_user_id"]
    assert inviter is not None
    store.org_invites[invite_id] = {
        **stored,
        "invited_by_user_id": None,
        "expires_at": "2000-01-01T00:00:00+00:00",
    }

    renewed = client.post(
        "/v1/team/invites",
        headers=admin_headers,
        json={"email": email, "role": "hiring_specialist"},
    )
    assert renewed.status_code == 201
    assert renewed.json()["invite_id"] == invite_id
    assert renewed.json()["role"] == "hiring_specialist"
    assert store.org_invites[invite_id]["invited_by_user_id"] == inviter

    accepted = client.post(
        "/v1/team/invites/accept",
        json={
            "invite_token": renewed.json()["invite_token"],
            "display_name": "Renewed Invitee",
        },
    )
    assert accepted.status_code == 200
    members = client.get("/v1/team/members", headers=admin_headers)
    assert members.status_code == 200
    assert [
        item["role"] for item in members.json()["items"] if item["email"] == email
    ] == ["hiring_specialist"]


def test_org_invite_derivation_refuses_repo_default_signing_key() -> None:
    settings = get_settings()
    previous_secret = settings.assessment_token_secret
    previous_keys = settings.jwt_signing_keys
    previous_kid = settings.jwt_active_kid
    settings.assessment_token_secret = None
    settings.jwt_active_kid = "v1"
    settings.jwt_signing_keys = {
        "v1": "aiw-dev-signing-key-change-me-now"
    }
    try:
        with pytest.raises(RuntimeError) as org_exc_info:
            derive_org_invite_token(
                invite_id=UUID(int=1),
                delivery_id=UUID(int=2),
            )
        with pytest.raises(RuntimeError) as assessment_exc_info:
            derive_assessment_launch_token(
                participant_id=UUID(int=3),
                delivery_id=UUID(int=4),
            )
    finally:
        settings.assessment_token_secret = previous_secret
        settings.jwt_signing_keys = previous_keys
        settings.jwt_active_kid = previous_kid

    for exc_info in (org_exc_info, assessment_exc_info):
        detail = str(exc_info.value)
        assert detail.startswith("jwt_signing_key_insecure_default:v1")
        assert "set AIW_JWT_SIGNING_KEYS" in detail
        assert "openssl rand -hex 32" in detail
        assert "aiw-dev-signing-key-change-me-now" not in detail


def test_org_invite_reserved_hash_equality_uses_constant_time_comparison(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    created = _create_invite(
        client,
        admin_headers,
        email="constant-time@example.test",
    )
    expected_hash = hashlib.sha256(
        created["invite_token"].encode("utf-8")
    ).hexdigest()
    with SessionLocal() as identity_db:
        invite = identity_db.get(OrgInviteModel, created["invite_id"])
        assert invite is not None
        expires_at = invite.expires_at

    comparisons: list[tuple[str, str]] = []
    original_compare_digest = hmac.compare_digest

    def _record_compare_digest(left: str, right: str) -> bool:
        comparisons.append((left, right))
        return original_compare_digest(left, right)

    monkeypatch.setattr(hmac, "compare_digest", _record_compare_digest)
    _validate_reserved_token(
        SimpleNamespace(
            kind="org_invite",
            org_invite_id=created["invite_id"],
            tenant_id=created["organization_id"],
            reserved_token_hash=expected_hash,
            reserved_token_expires_at=expires_at,
        ),
        db=None,
    )

    assert comparisons == [(expected_hash, expected_hash)]


def test_org_invite_delivery_fails_closed_on_missing_token_placeholder(
    client,
    admin_headers,
) -> None:
    created = _create_invite(
        client,
        admin_headers,
        email="missing-placeholder@example.test",
    )
    previous = _configure_email()
    try:
        response = client.post(
            f"/v1/team/invites/{created['invite_id']}/send",
            headers=admin_headers,
        )
    finally:
        _restore_email(previous)
    assert response.status_code == 202
    delivery = response.json()

    with SessionLocal() as db:
        row = db.get(EmailDeliveryModel, delivery["id"])
        assert row is not None
        assert row.text_body is not None
        row.text_body = row.text_body.replace(
            "__AIW_ORG_INVITE_TOKEN__",
            "missing",
        )
        db.commit()

    with pytest.raises(
        InviteDeliveryPermanentError,
        match="token placeholder is invalid",
    ) as exc_info:
        begin_delivery_attempt(
            tenant_id=created["organization_id"],
            delivery_id=UUID(delivery["id"]),
            job_id=UUID(delivery["job_id"]),
            attempt_no=1,
        )
    assert exc_info.value.error_class == "delivery_payload_invalid"


def test_org_invite_delivery_fails_closed_after_token_secret_rotation(
    client,
    admin_headers,
) -> None:
    settings = get_settings()
    previous_secret = settings.assessment_token_secret
    previous_email = _configure_email()
    settings.assessment_token_secret = "1" * 64
    try:
        created = _create_invite(
            client,
            admin_headers,
            email="rotated-secret@example.test",
        )
        response = client.post(
            f"/v1/team/invites/{created['invite_id']}/send",
            headers=admin_headers,
        )
        assert response.status_code == 202
        delivery = response.json()
        settings.assessment_token_secret = "2" * 64

        with pytest.raises(
            InviteDeliveryPermanentError,
            match="token cannot be reconstructed",
        ) as exc_info:
            begin_delivery_attempt(
                tenant_id=created["organization_id"],
                delivery_id=UUID(delivery["id"]),
                job_id=UUID(delivery["job_id"]),
                attempt_no=1,
            )
        assert exc_info.value.error_class == "reserved_token_invalid"
    finally:
        settings.assessment_token_secret = previous_secret
        _restore_email(previous_email)


def test_org_invite_delivery_retry_materializes_identical_send_payload(
    client,
    admin_headers,
) -> None:
    created = _create_invite(
        client,
        admin_headers,
        email="stable-retry@example.test",
    )
    previous = _configure_email()
    try:
        response = client.post(
            f"/v1/team/invites/{created['invite_id']}/send",
            headers=admin_headers,
        )
    finally:
        _restore_email(previous)
    assert response.status_code == 202
    delivery = response.json()

    first = begin_delivery_attempt(
        tenant_id=created["organization_id"],
        delivery_id=UUID(delivery["id"]),
        job_id=UUID(delivery["job_id"]),
        attempt_no=1,
    )
    second = begin_delivery_attempt(
        tenant_id=created["organization_id"],
        delivery_id=UUID(delivery["id"]),
        job_id=UUID(delivery["job_id"]),
        attempt_no=2,
    )

    assert second.html_body == first.html_body
    assert second.text_body == first.text_body
    assert second.idempotency_key == first.idempotency_key
