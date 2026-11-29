from __future__ import annotations

import threading
import time

from fastapi import HTTPException
from sqlalchemy import select, text

from app.db.session import SessionLocal
from app.models.identity import OrgInviteModel
from app.repositories.store import store
from app.services.org_directory import ensure_organization
from app.services.org_invite_revoke import revoke_invite
from tests_tenancy_postgres.staff_identity import provisioned_access_token


def _create_invite(client, admin_headers, *, email: str) -> dict:
    response = client.post(
        "/v1/team/invites",
        headers=admin_headers,
        json={"email": email, "role": "hiring_specialist"},
    )
    assert response.status_code == 201
    return response.json()


def _set_original_inviter(invite_id: str) -> None:
    store.org_invites[invite_id] = {
        **store.org_invites[invite_id],
        "invited_by_user_id": "original-inviter",
    }


def _revoke(client, headers, invite_id: str):
    return client.post(f"/v1/team/invites/{invite_id}/revoke", headers=headers)


def test_revoke_pending_invite_keeps_original_inviter(client, admin_headers) -> None:
    invite = _create_invite(client, admin_headers, email="revoke-pending@example.test")
    _set_original_inviter(invite["invite_id"])

    revoked = _revoke(client, admin_headers, invite["invite_id"])

    assert revoked.status_code == 200
    assert revoked.json()["status"] == "revoked"
    stored = store.org_invites[invite["invite_id"]]
    assert stored["status"] == "revoked"
    assert stored["revoked_at"] is not None
    assert stored["invited_by_user_id"] == "original-inviter"


def test_revoke_accepted_invite_is_refused_and_row_unchanged(client, admin_headers) -> None:
    invite = _create_invite(client, admin_headers, email="revoke-accepted@example.test")
    _set_original_inviter(invite["invite_id"])
    accepted = client.post(
        "/v1/team/invites/accept",
        json={"invite_token": invite["invite_token"], "display_name": "Accepted"},
    )
    assert accepted.status_code == 200
    before = dict(store.org_invites[invite["invite_id"]])

    refused = _revoke(client, admin_headers, invite["invite_id"])

    assert refused.status_code == 409
    assert refused.json()["error_code"] == "invite_not_pending"
    assert refused.json()["detail"] == "Invite is not pending"
    assert store.org_invites[invite["invite_id"]] == before
    assert before["status"] == "accepted"
    assert before["invited_by_user_id"] == "original-inviter"


def test_repeat_revoke_returns_revoked_invite(client, admin_headers) -> None:
    invite = _create_invite(client, admin_headers, email="revoke-twice@example.test")
    _set_original_inviter(invite["invite_id"])

    first = _revoke(client, admin_headers, invite["invite_id"])
    second = _revoke(client, admin_headers, invite["invite_id"])

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["status"] == "revoked"
    assert second.json()["invite_id"] == invite["invite_id"]
    assert store.org_invites[invite["invite_id"]]["invited_by_user_id"] == "original-inviter"


def test_revoke_other_tenant_invite_is_not_found(client, admin_headers) -> None:
    invite = _create_invite(client, admin_headers, email="revoke-cross-tenant@example.test")
    ensure_organization("tenant_b")
    token = provisioned_access_token(role="admin", user_id="admin_b", tenant_id="tenant_b").access_token

    refused = _revoke(client, {"Authorization": f"Bearer {token}"}, invite["invite_id"])

    assert refused.status_code == 404
    assert store.org_invites[invite["invite_id"]]["status"] == "pending"


def test_revoke_waiting_on_an_accept_lock_is_refused_after_the_accept_commits(client, admin_headers) -> None:
    invite = _create_invite(client, admin_headers, email="revoke-race@example.test")
    outcome: dict[str, object] = {}

    def revoke_in_thread() -> None:
        try:
            outcome["result"] = revoke_invite(organization_id="tenant_a", invite_id=invite["invite_id"])
        except HTTPException as exc:
            outcome["result"] = exc

    with SessionLocal() as accept_db:
        row = accept_db.scalar(
            select(OrgInviteModel).where(OrgInviteModel.id == invite["invite_id"]).with_for_update()
        )
        row.status = "accepted"
        accept_pid = accept_db.scalar(text("SELECT pg_backend_pid()"))
        thread = threading.Thread(target=revoke_in_thread)
        thread.start()
        deadline = time.monotonic() + 10
        with SessionLocal() as probe:
            while not probe.scalar(
                text("SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))"),
                {"pid": accept_pid},
            ):
                assert time.monotonic() < deadline, "revoke never waited on the accept lock"
                probe.rollback()
                time.sleep(0.02)
        accept_db.commit()
    thread.join(timeout=10)

    assert isinstance(outcome["result"], HTTPException)
    assert outcome["result"].status_code == 409
    assert store.org_invites[invite["invite_id"]]["status"] == "accepted"


def _revoke_audits(invite_id: str) -> list[dict]:
    return [
        item
        for item in store.audit_logs
        if item.get("action") == "revoke_invite" and item.get("resource_id") == invite_id
    ]


def test_revoke_audits_the_revoking_admin_only_on_success(client, admin_headers) -> None:
    revoked_invite = _create_invite(client, admin_headers, email="revoke-audit@example.test")
    accepted_invite = _create_invite(client, admin_headers, email="revoke-audit-accepted@example.test")
    accepted = client.post(
        "/v1/team/invites/accept",
        json={"invite_token": accepted_invite["invite_token"], "display_name": "Accepted"},
    )
    assert accepted.status_code == 200

    assert _revoke(client, admin_headers, revoked_invite["invite_id"]).status_code == 200
    assert _revoke(client, admin_headers, accepted_invite["invite_id"]).status_code == 409

    audits = _revoke_audits(revoked_invite["invite_id"])
    assert len(audits) == 1
    assert audits[0]["tenant_id"] == "tenant_a"
    assert audits[0]["actor_role"] == "admin"
    assert audits[0]["resource_type"] == "org_invite"
    assert audits[0]["metadata"] == {"actor_id": "admin_1"}
    assert _revoke_audits(accepted_invite["invite_id"]) == []


def test_repeat_revoke_writes_no_second_audit_row(client, admin_headers) -> None:
    invite = _create_invite(client, admin_headers, email="revoke-audit-twice@example.test")

    assert _revoke(client, admin_headers, invite["invite_id"]).status_code == 200
    repeat = _revoke(client, admin_headers, invite["invite_id"])

    assert repeat.status_code == 200
    assert repeat.json()["status"] == "revoked"
    assert len(_revoke_audits(invite["invite_id"])) == 1
