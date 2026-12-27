import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import partial

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.db.session import SessionLocal
from app.models.identity import OrgInviteModel
from app.repositories.store import store
from app.services.org_directory import (
    PENDING_INVITE_EXISTS_DETAIL,
    accept_team_invite,
    create_invite,
    ensure_organization,
)
from app.services.org_invite_revoke import revoke_invite
from app.services.org_invite_tokens import hash_org_invite_token


def _create(role, tenant="tenant_a"):
    return create_invite(
        organization_id=tenant, email="renew@example.test", role=role, invited_by_user_id="admin_1",
    )


def _expired(tenant="tenant_a"):
    invite = _create("admin", tenant)
    with SessionLocal.begin() as db:
        db.get(OrgInviteModel, invite.invite_id).expires_at = datetime(2000, 1, 1, tzinfo=timezone.utc)
    return invite


def _wait_for_blocker(db, pid):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        waiter = db.scalar(text(
            "SELECT pid FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))"
        ), {"pid": pid})
        if waiter is not None:
            return waiter
        db.rollback()
        time.sleep(0.02)
    pytest.fail("invite writer did not wait for the row lock")


def _race(invite, first, second):
    # Queue both operations before releasing the row. The second waits behind the first.
    with ThreadPoolExecutor(max_workers=2) as pool:
        with SessionLocal.begin() as holder, SessionLocal() as probe:
            holder.get(OrgInviteModel, invite.invite_id, with_for_update=True)
            pid = holder.scalar(text("SELECT pg_backend_pid()"))
            winner = pool.submit(first)
            first_pid = _wait_for_blocker(probe, pid)
            probe.rollback()
            loser = pool.submit(second)
            _wait_for_blocker(probe, first_pid)
    return winner.result(), loser.exception()


def _assert_conflict(error):
    assert isinstance(error, HTTPException)
    assert error.status_code == 409
    assert error.detail == PENDING_INVITE_EXISTS_DETAIL


def test_only_one_renewal_wins(client):
    invite = _expired()
    winner, error = _race(invite, partial(_create, "hiring_specialist"), partial(_create, "hiring_manager"))
    _assert_conflict(error)
    stored = store.org_invites[invite.invite_id]
    assert winner.invite_id == invite.invite_id
    assert stored["role"] == winner.role == "hiring_specialist"
    assert stored["invite_token_hash"] == hash_org_invite_token(winner.invite_token)


def test_accept_waiting_on_renewal_rejects_old_token(client):
    invite = _expired()
    accept = partial(accept_team_invite, invite_token=invite.invite_token, display_name="Invitee")
    _, error = _race(invite, partial(_create, "hiring_specialist"), accept)
    assert isinstance(error, HTTPException)
    assert error.status_code == 404
    assert store.org_invites[invite.invite_id]["status"] == "pending"


def test_renewal_waiting_on_revocation_cannot_restore_invite(client):
    invite = _expired()
    revoke = partial(revoke_invite, organization_id="tenant_a", invite_id=invite.invite_id)
    (_, revoked), error = _race(invite, revoke, partial(_create, "hiring_specialist"))
    assert revoked
    _assert_conflict(error)
    stored = store.org_invites[invite.invite_id]
    assert stored["status"] == "revoked"
    assert stored["revoked_at"] is not None
    assert stored["role"] == "admin"


def test_renewal_preserves_other_tenants_invite_and_invalidates_old_token(client):
    ensure_organization("tenant_b")
    other = _expired("tenant_b")
    before = store.org_invites[other.invite_id]
    invite = _expired()
    assert _create("hiring_specialist").invite_id == invite.invite_id
    with pytest.raises(HTTPException) as exc:
        accept_team_invite(invite_token=invite.invite_token, display_name="Invitee")
    assert exc.value.status_code == 404
    assert store.org_invites[other.invite_id] == before


def test_renewal_waiting_on_acceptance_cannot_restore_invite(client):
    invite = _create("admin")
    accept = partial(accept_team_invite, invite_token=invite.invite_token, display_name="Invitee")
    _, error = _race(invite, accept, partial(_create, "hiring_specialist"))
    _assert_conflict(error)
    stored = store.org_invites[invite.invite_id]
    assert stored["status"] == "accepted"
    assert stored["role"] == "admin"
