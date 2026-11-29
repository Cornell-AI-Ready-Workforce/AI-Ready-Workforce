from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
from typing import Any

from error_log_helpers import SENTINEL, error_logs as error_logs

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.security import UserContext
from app.db.session import SessionLocal
from app.models.email import (
    EmailDeliveryModel,
)
from app.models.jobs import (
    JobRunModel,
)
from app.models.identity import (
    OrgInviteModel,
)
from app.services.assessment_invites import (
    InviteDeliveryConfig,
    InviteDeliveryResult,
    InviteMessage,
)
from app.services.email_templates import EmailTemplateError
from app.services.jobs import process_jobs_once
from app.services.org_directory import (
    ensure_membership,
    ensure_organization,
    ensure_user,
)
from app.repositories.store import store
from app.repositories import audit
from app.repositories.runtime import governance_repository


class _RecordingTransport:
    def __init__(self) -> None:
        self.calls: list[
            tuple[InviteDeliveryConfig, InviteMessage, str]
        ] = []

    def send(
        self,
        config: InviteDeliveryConfig,
        message: InviteMessage,
        *,
        idempotency_key: str,
    ) -> InviteDeliveryResult:
        self.calls.append((config, message, idempotency_key))
        return InviteDeliveryResult(provider_message_id="email_org_invite_1")


def _configure_email() -> tuple[str | None, str | None, str | None]:
    settings = get_settings()
    previous = (
        settings.resend_api_key,
        settings.email_from,
        settings.app_base_url,
    )
    settings.resend_api_key = "re_test_key"
    settings.email_from = "AI-Ready Workforce <invites@example.test>"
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


def _create_invite(
    client,
    admin_headers: dict[str, str],
    *,
    email: str = "new.staff@example.test",
) -> dict[str, Any]:
    ensure_organization(
        "tenant_a",
        slug="tenant-a",
        name="Tenant A",
    )
    response = client.post(
        "/v1/team/invites",
        headers=admin_headers,
        json={"email": email, "role": "hiring_specialist"},
    )
    assert response.status_code == 201
    return response.json()


@pytest.mark.parametrize(
    ("invite_state", "expected_status", "expected_detail"),
    [
        (
            "invalid",
            404,
            "Invitation token is invalid. Use the link from your invitation email.",
        ),
        (
            "expired",
            410,
            "This invitation has expired. Ask an organization administrator to send a new invitation.",
        ),
        (
            "accepted",
            409,
            "This invitation has already been accepted. Sign in to continue.",
        ),
        (
            "revoked",
            410,
            "This invitation was revoked. Ask an organization administrator for a new invitation.",
        ),
    ],
)
def test_production_org_invite_acceptance_token_state_matrix(
    client,
    admin_headers,
    invite_state: str,
    expected_status: int,
    expected_detail: str,
) -> None:
    token = "not-a-real-invite-token"
    if invite_state != "invalid":
        invite = _create_invite(
            client,
            admin_headers,
            email=f"{invite_state}.staff@example.test",
        )
        token = invite["invite_token"]
        stored = store.org_invites[invite["invite_id"]]
        if invite_state == "expired":
            stored = {
                **stored,
                "expires_at": (
                    datetime.now(timezone.utc) - timedelta(seconds=1)
                ).isoformat(),
            }
        elif invite_state == "accepted":
            stored = {
                **stored,
                "status": "accepted",
                "accepted_at": datetime.now(timezone.utc).isoformat(),
            }
        elif invite_state == "revoked":
            stored = {
                **stored,
                "status": "revoked",
                "revoked_at": datetime.now(timezone.utc).isoformat(),
            }
        store.org_invites[invite["invite_id"]] = stored

    response = client.post(
        "/v1/team/invites/accept",
        json={
            "invite_token": token,
            "display_name": "Invited Staff",
        },
    )

    assert response.status_code == expected_status
    assert response.json()["detail"] == expected_detail


def test_production_org_invite_acceptance_does_not_mutate_preexisting_cross_tenant_identity(
    client,
    admin_headers,
) -> None:
    email = "identity.bound@example.test"
    invite = _create_invite(client, admin_headers, email=email)
    ensure_organization(
        "tenant_b",
        slug="tenant-b",
        name="Tenant B",
    )
    ensure_user(
        "email-bound-user",
        email=email.upper(),
        display_name="Existing Name",
        is_active=False,
    )
    ensure_membership(
        organization_id="tenant_b",
        user_id="email-bound-user",
        role="admin",
    )
    identity_before_acceptance = dict(store.users["email-bound-user"])

    rejected = client.post(
        "/v1/team/invites/accept",
        json={
            "invite_token": invite["invite_token"],
            "display_name": "Accepted Name",
            "user_id": "caller-chosen-user",
        },
    )

    assert rejected.status_code == 422
    assert all(
        membership["user_id"] != "caller-chosen-user"
        for membership in store.memberships.values()
    )

    accepted = client.post(
        "/v1/team/invites/accept",
        json={
            "invite_token": invite["invite_token"],
            "display_name": "Accepted Name",
        },
    )

    assert accepted.status_code == 200
    assert accepted.json() == {
        "org_slug": "tenant-a",
        "organization_name": "Tenant A",
        "display_name": "Existing Name",
    }
    tenant_a_membership = next(
        item
        for item in store.memberships.values()
        if item["organization_id"] == "tenant_a"
        and item["user_id"] == "email-bound-user"
    )
    assert tenant_a_membership["role"] == "hiring_specialist"
    assert tenant_a_membership["is_active"] is True
    tenant_b_membership = next(
        item
        for item in store.memberships.values()
        if item["organization_id"] == "tenant_b"
        and item["user_id"] == "email-bound-user"
    )
    assert tenant_b_membership["role"] == "admin"
    assert tenant_b_membership["is_active"] is True
    assert store.users["email-bound-user"] == identity_before_acceptance
    assert store.users["email-bound-user"]["display_name"] == "Existing Name"
    assert store.users["email-bound-user"]["is_active"] is False
    assert (
        store.org_invites[invite["invite_id"]]["accepted_by_user_id"]
        == "email-bound-user"
    )


def test_production_org_invite_acceptance_creates_server_derived_identity(
    client,
    admin_headers,
) -> None:
    invite = _create_invite(
        client,
        admin_headers,
        email="new.identity@example.test",
    )

    accepted = client.post(
        "/v1/team/invites/accept",
        json={
            "invite_token": invite["invite_token"],
            "display_name": "New Identity",
        },
    )

    assert accepted.status_code == 200
    accepted_user_id = store.org_invites[invite["invite_id"]][
        "accepted_by_user_id"
    ]
    assert accepted_user_id
    assert accepted_user_id.startswith("invite:")
    assert store.users[accepted_user_id]["email"] == "new.identity@example.test"
    assert any(
        membership["user_id"] == accepted_user_id
        and membership["organization_id"] == "tenant_a"
        for membership in store.memberships.values()
    )


def test_production_org_invite_acceptance_rejects_invalid_stored_org_slug(
    client,
    admin_headers,
) -> None:
    invite = _create_invite(
        client,
        admin_headers,
        email="invalid.slug@example.test",
    )
    organization = store.organizations["tenant_a"]
    store.organizations["tenant_a"] = {
        **organization,
        "slug": "evil.example/path",
    }

    response = client.post(
        "/v1/team/invites/accept",
        json={
            "invite_token": invite["invite_token"],
            "display_name": "Invalid Slug",
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "The organization for this invitation has an invalid workspace "
        "address. Contact support before retrying."
    )
    assert store.org_invites[invite["invite_id"]]["status"] == "pending"


def test_dev_org_invite_accept_route_is_removed(
    client,
    admin_headers,
) -> None:
    invite = _create_invite(
        client,
        admin_headers,
        email="removed.dev.route@example.test",
    )

    response = client.post(
        "/v1/dev/invites/accept",
        headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
        json={
            "invite_token": invite["invite_token"],
            "user_id": "caller-chosen-user",
            "display_name": "Removed Route",
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Not Found"
    assert store.org_invites[invite["invite_id"]]["status"] == "pending"


def test_org_invite_send_and_accept_runs_on_durable_email_rails(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    invite = _create_invite(client, admin_headers)
    original_token = invite["invite_token"]
    assert invite["expires_at"]

    with SessionLocal() as db:
        assert (
            db.scalar(
                select(func.count()).select_from(EmailDeliveryModel)
            )
            == 0
        )
        assert (
            db.scalar(
                select(func.count())
                .select_from(JobRunModel)
                .where(JobRunModel.job_type == "send_email")
            )
            == 0
        )

    transport = _RecordingTransport()
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )
    previous = _configure_email()
    try:
        queued_response = client.post(
            f"/v1/team/invites/{invite['invite_id']}/send",
            headers=admin_headers,
        )
        assert queued_response.status_code == 202
        queued = queued_response.json()
        assert queued["kind"] == "org_invite"
        assert queued["org_invite_id"] == invite["invite_id"]
        assert queued["status"] == "queued"
        assert queued["provider_message_id"] is None
        assert queued["attempts"] == 0
        assert queued["job_id"]
        with SessionLocal() as db:
            queued_delivery = db.get(EmailDeliveryModel, queued["id"])
            assert queued_delivery is not None
            assert queued_delivery.html_body is not None
            assert queued_delivery.text_body is not None
            assert "__AIW_ORG_INVITE_TOKEN__" in queued_delivery.html_body
            assert "__AIW_ORG_INVITE_TOKEN__" in queued_delivery.text_body
        assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    assert len(transport.calls) == 1
    _config, message, idempotency_key = transport.calls[0]
    assert idempotency_key == f"org_invite/{queued['id']}"
    assert message.html_body
    assert message.text_body
    assert "Tenant A" in message.html_body
    assert "Tenant A" in message.text_body
    assert "/invites/accept?token=" in message.html_body
    assert "/invites/accept?token=" in message.text_body

    emailed_token = (
        message.text_body.split("/invites/accept?token=", 1)[1]
        .splitlines()[0]
        .strip()
    )
    assert emailed_token
    assert emailed_token != original_token
    persisted_invite = store.org_invites[invite["invite_id"]]
    assert persisted_invite["invite_token_hash"] == hashlib.sha256(
        emailed_token.encode("utf-8")
    ).hexdigest()
    with SessionLocal() as db:
        persisted_delivery = db.get(EmailDeliveryModel, queued["id"])
        assert persisted_delivery is not None
        assert persisted_delivery.html_body is not None
        assert persisted_delivery.text_body is not None
        assert emailed_token not in persisted_delivery.html_body
        assert emailed_token not in persisted_delivery.text_body
    persisted_expiry = datetime.fromisoformat(
        str(persisted_invite["expires_at"])
    )
    if persisted_expiry.tzinfo is None:
        persisted_expiry = persisted_expiry.replace(tzinfo=timezone.utc)
    assert persisted_expiry > datetime.now(timezone.utc)

    with SessionLocal() as db:
        delivery = db.get(EmailDeliveryModel, queued["id"])
        job = db.get(JobRunModel, queued["job_id"])
        assert delivery is not None
        assert job is not None
        assert delivery.status == "sent"
        assert delivery.provider_message_id == "email_org_invite_1"
        assert delivery.attempts == 1
        assert job.status == "completed"

    accepted = client.post(
        "/v1/team/invites/accept",
        json={
            "invite_token": emailed_token,
            "display_name": "New Staff",
        },
    )
    assert accepted.status_code == 200
    assert accepted.json() == {
        "org_slug": "tenant-a",
        "organization_name": "Tenant A",
        "display_name": "New Staff",
    }
    assert store.org_invites[invite["invite_id"]]["status"] == "accepted"

    members = client.get("/v1/team/members", headers=admin_headers)
    assert members.status_code == 200
    membership = next(
        item
        for item in members.json()["items"]
        if item["email"] == "new.staff@example.test"
    )
    assert membership["role"] == "hiring_specialist"
    assert membership["is_active"] is True


def test_org_invite_send_configuration_failure_is_explicit_and_audited(
    client,
    admin_headers,
    caplog,
) -> None:
    invite = _create_invite(client, admin_headers)
    original_token = invite["invite_token"]
    previous = _configure_email()
    get_settings().resend_api_key = None
    request_id = "opt-009-org-invite-config"
    try:
        with caplog.at_level("ERROR", logger="aiw.email_delivery"):
            response = client.post(
                f"/v1/team/invites/{invite['invite_id']}/send",
                headers={**admin_headers, "X-Request-ID": request_id},
            )
    finally:
        _restore_email(previous)

    assert response.status_code == 503
    assert response.json() == {
        "detail": (
            "Email delivery is currently unavailable. "
            "Check the email delivery configuration and retry."
        ),
        "error_code": "email_delivery_unavailable",
        "error_detail": (
            "Email delivery is currently unavailable. "
            "Check the email delivery configuration and retry."
        ),
        "request_id": request_id,
    }
    assert "AIW_RESEND_API_KEY" not in response.text
    assert '"error_detail": "error_class=InviteDeliveryConfigError; email_check=AIW_RESEND_API_KEY_missing"' in caplog.text
    assert request_id in caplog.text
    assert store.org_invites[invite["invite_id"]][
        "invite_token_hash"
    ] == hashlib.sha256(original_token.encode("utf-8")).hexdigest()
    with SessionLocal() as db:
        assert (
            db.scalar(
                select(func.count()).select_from(EmailDeliveryModel)
            )
            == 0
        )
    failures = [
        item
        for item in store.audit_logs
        if item.get("action") == "send_invite_failed"
        and item.get("resource_id") == invite["invite_id"]
    ]
    assert len(failures) == 1
    assert failures[0]["metadata"] == {
        "provider": "resend",
        "error_class": "config",
    }


def test_org_invite_success_audit_failure_returns_committed_202(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    invite = _create_invite(client, admin_headers)
    previous = _configure_email()
    request_id = "opt-009-org-success-audit"

    def _fail_audit(_entry):
        raise RuntimeError("audit backend unavailable")

    monkeypatch.setattr(
        governance_repository, "append_audit_log",
        _fail_audit,
    )
    try:
        with caplog.at_level("ERROR", logger="aiw.email_delivery"):
            response = client.post(
                f"/v1/team/invites/{invite['invite_id']}/send",
                headers={**admin_headers, "X-Request-ID": request_id},
            )
    finally:
        _restore_email(previous)

    assert response.status_code == 202
    delivery = response.json()
    assert delivery["status"] == "queued"
    with SessionLocal() as db:
        assert (
            db.scalar(
                select(func.count()).select_from(EmailDeliveryModel)
            )
            == 1
        )
        assert (
            db.scalar(
                select(func.count())
                .select_from(JobRunModel)
                .where(JobRunModel.job_type == "send_email")
            )
            == 1
        )
    assert '"event": "email_delivery_success_audit_failed"' in caplog.text
    assert request_id in caplog.text
    assert delivery["id"] in caplog.text
    assert delivery["job_id"] in caplog.text
    assert '"error_detail": "error_class=RuntimeError"' in caplog.text


def test_org_invite_worker_token_secret_failure_is_typed_configuration(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    invite = _create_invite(client, admin_headers)
    transport = _RecordingTransport()
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )
    previous = _configure_email()
    try:
        queued_response = client.post(
            f"/v1/team/invites/{invite['invite_id']}/send",
            headers={
                **admin_headers,
                "X-Request-ID": "opt-009-org-worker-token-config",
            },
        )
        assert queued_response.status_code == 202
        queued = queued_response.json()
        monkeypatch.setattr(
            get_settings(),
            "assessment_token_secret",
            "not-64-hex",
        )
        assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    assert transport.calls == []
    with SessionLocal() as db:
        delivery = db.get(EmailDeliveryModel, queued["id"])
        job = db.get(JobRunModel, queued["job_id"])
        assert delivery is not None
        assert job is not None
        assert delivery.status == "failed"
        assert delivery.last_error_class == "config"
        assert job.status == "failed_permanent"
        assert job.error_code == "email_config"
        assert job.error_detail == delivery.last_error_detail


def test_org_invite_enqueue_failure_explains_rotated_link_and_is_audited(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    invite = _create_invite(client, admin_headers)
    original_token = invite["invite_token"]

    def _fail_enqueue(**_kwargs):
        raise RuntimeError("tenant plane unavailable")

    monkeypatch.setattr(
        "app.services.email_deliveries.enqueue_email_delivery",
        _fail_enqueue,
    )
    previous = _configure_email()
    try:
        response = client.post(
            f"/v1/team/invites/{invite['invite_id']}/send",
            headers=admin_headers,
        )
    finally:
        _restore_email(previous)

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "The invite link was regenerated and the previously distributed "
        "link was invalidated, but email queueing failed. Retry the send."
    )
    assert (
        store.org_invites[invite["invite_id"]]["invite_token_hash"]
        != hashlib.sha256(original_token.encode("utf-8")).hexdigest()
    )
    failures = [
        item
        for item in store.audit_logs
        if item.get("action") == "send_invite_failed"
        and item.get("resource_id") == invite["invite_id"]
    ]
    assert len(failures) == 1
    assert failures[0]["metadata"] == {
        "provider": "resend",
        "error_class": "enqueue_failed",
    }


def test_org_invite_enqueue_failure_still_returns_503_when_audit_fails(
    client,
    admin_headers,
    monkeypatch,
    error_logs,
) -> None:
    invite = _create_invite(client, admin_headers)

    def _fail_enqueue(**_kwargs):
        raise RuntimeError(SENTINEL)

    def _fail_audit(*_args, **_kwargs):
        raise RuntimeError(SENTINEL)

    monkeypatch.setattr(
        "app.services.email_deliveries.enqueue_email_delivery",
        _fail_enqueue,
    )
    monkeypatch.setattr(audit, "audit", _fail_audit)
    previous = _configure_email()
    try:
        response = client.post(
            f"/v1/team/invites/{invite['invite_id']}/send",
            headers=admin_headers,
        )
    finally:
        _restore_email(previous)

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "The invite link was regenerated and the previously distributed "
        "link was invalidated, but email queueing failed. Retry the send."
    )
    error_logs("RuntimeError", frames=True)


def test_org_invite_send_is_admin_only(
    client,
    admin_headers,
    hiring_specialist_headers,
) -> None:
    invite = _create_invite(client, admin_headers)

    response = client.post(
        f"/v1/team/invites/{invite['invite_id']}/send",
        headers=hiring_specialist_headers,
    )

    assert response.status_code == 403


def test_org_invite_render_failure_does_not_rotate_live_token(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    invite = _create_invite(client, admin_headers)
    with SessionLocal() as db:
        invite_row = db.get(OrgInviteModel, invite["invite_id"])
        assert invite_row is not None
        before_token_hash = invite_row.invite_token_hash
        before_expires_at = invite_row.expires_at

    def _fail_render(**_kwargs):
        raise EmailTemplateError("org invite template unavailable")

    monkeypatch.setattr(
        "app.services.org_directory.build_org_invite_message",
        _fail_render,
    )
    previous = _configure_email()
    try:
        from app.services.org_directory import send_org_invite

        with pytest.raises(
            EmailTemplateError,
            match="template unavailable",
        ):
            send_org_invite(
                invite_id=invite["invite_id"],
                user=UserContext(
                    role="admin",
                    user_id="admin_1",
                    organization_id="tenant_a",
                    org_slug="tenant-a",
                ),
            )
    finally:
        _restore_email(previous)

    with SessionLocal() as db:
        invite_row = db.get(OrgInviteModel, invite["invite_id"])
        assert invite_row is not None
        assert invite_row.invite_token_hash == before_token_hash
        assert invite_row.expires_at == before_expires_at
        assert (
            db.scalar(
                select(func.count()).select_from(EmailDeliveryModel)
            )
            == 0
        )


def test_org_invite_render_failure_has_safe_correlated_http_contract(
    client,
    admin_headers,
    monkeypatch,
    caplog,
) -> None:
    invite = _create_invite(client, admin_headers)
    with SessionLocal() as db:
        invite_row = db.get(OrgInviteModel, invite["invite_id"])
        assert invite_row is not None
        before_token_hash = invite_row.invite_token_hash
        before_expires_at = invite_row.expires_at
    request_id = "opt-009-org-render-failure"

    def _fail_render(**_kwargs):
        raise EmailTemplateError(
            "template path /srv/private/templates/org-invite.html is unreadable"
        )

    monkeypatch.setattr(
        "app.services.org_directory.build_org_invite_message",
        _fail_render,
    )
    previous = _configure_email()
    try:
        with caplog.at_level("ERROR", logger="aiw.email_delivery"):
            response = client.post(
                f"/v1/team/invites/{invite['invite_id']}/send",
                headers={**admin_headers, "X-Request-ID": request_id},
            )
    finally:
        _restore_email(previous)

    assert response.status_code == 503
    assert response.json() == {
        "detail": (
            "Email delivery did not complete. "
            "Use the request ID to investigate the server logs."
        ),
        "error_code": "email_message_render_failed",
        "error_detail": (
            "Email delivery did not complete. "
            "Use the request ID to investigate the server logs."
        ),
        "request_id": request_id,
    }
    assert "/srv/private" not in response.text
    assert '"error_detail": "error_class=EmailTemplateError"' in caplog.text
    assert request_id in caplog.text
    with SessionLocal() as db:
        invite_row = db.get(OrgInviteModel, invite["invite_id"])
        assert invite_row is not None
        assert invite_row.invite_token_hash == before_token_hash
        assert invite_row.expires_at == before_expires_at
        assert (
            db.scalar(
                select(func.count()).select_from(EmailDeliveryModel)
            )
            == 0
        )
        assert (
            db.scalar(
                select(func.count())
                .select_from(JobRunModel)
                .where(JobRunModel.job_type == "send_email")
            )
            == 0
        )


def test_latest_org_invite_send_invalidates_earlier_reserved_token(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    invite = _create_invite(client, admin_headers)
    transport = _RecordingTransport()
    monkeypatch.setattr(
        "app.services.send_email_job.get_invite_transport",
        lambda: transport,
    )
    previous = _configure_email()
    try:
        first_response = client.post(
            f"/v1/team/invites/{invite['invite_id']}/send",
            headers=admin_headers,
        )
        second_response = client.post(
            f"/v1/team/invites/{invite['invite_id']}/send",
            headers=admin_headers,
        )
        assert first_response.status_code == 202
        assert second_response.status_code == 202
        first = first_response.json()
        second = second_response.json()

        assert process_jobs_once() is True
        assert process_jobs_once() is True
    finally:
        _restore_email(previous)

    with SessionLocal() as db:
        first_delivery = db.get(EmailDeliveryModel, first["id"])
        second_delivery = db.get(EmailDeliveryModel, second["id"])
        assert first_delivery is not None
        assert second_delivery is not None
        assert first_delivery.status == "failed"
        assert first_delivery.last_error_class == "reserved_token_invalid"
        assert second_delivery.status == "sent"
    assert len(transport.calls) == 1
    assert transport.calls[0][2] == f"org_invite/{second['id']}"


def test_create_after_org_invite_send_requires_deliberate_rotation_path(
    client,
    admin_headers,
) -> None:
    invite = _create_invite(
        client,
        admin_headers,
        email="already-emailed@example.test",
    )
    previous = _configure_email()
    try:
        sent = client.post(
            f"/v1/team/invites/{invite['invite_id']}/send",
            headers=admin_headers,
        )
        sent_token_hash = store.org_invites[
            invite["invite_id"]
        ]["invite_token_hash"]
        recreated = client.post(
            "/v1/team/invites",
            headers=admin_headers,
            json={
                "email": invite["email"],
                "role": invite["role"],
            },
        )
    finally:
        _restore_email(previous)

    assert sent.status_code == 202
    assert recreated.status_code == 409
    assert recreated.json()["error_code"] == "pending_invite_exists"
    assert recreated.json()["detail"] == (
        "A pending invite already exists for this email. Use Send invite on "
        "the pending row, or revoke and recreate."
    )
    assert (
        store.org_invites[invite["invite_id"]]["invite_token_hash"]
        == sent_token_hash
    )
