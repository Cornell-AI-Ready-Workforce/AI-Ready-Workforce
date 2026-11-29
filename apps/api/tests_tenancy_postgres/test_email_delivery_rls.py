from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, IntegrityError


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]

def _set_tenant(conn, tenant_id: str | None) -> None:
    conn.execute(
        text("SELECT set_config('app.current_tenant_id', :value, true)"),
        {"value": tenant_id or ""},
    )


def test_migrated_invite_hash_schema_keeps_email_delivery_force_rls(
    owner_engine: Engine,
) -> None:
    with owner_engine.connect() as conn:
        force_rls = conn.execute(
            text(
                "SELECT relforcerowsecurity FROM pg_class "
                "WHERE relname = 'email_deliveries'"
            )
        ).scalar_one()
        invite_columns = set(
            conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() "
                    "AND table_name = 'org_invites'"
                )
            ).scalars()
        )

    assert force_rls is True
    assert "invite_token_hash" in invite_columns
    assert "invite_token" not in invite_columns


def _seed_org_delivery(
    owner_engine: Engine,
    *,
    tenant_id: str,
    provider_message_id: str,
    svix_id: str,
) -> tuple[str, str]:
    invite_id = str(uuid4())
    delivery_id = str(uuid4())
    event_id = str(uuid4())
    now = datetime.now(timezone.utc)
    with owner_engine.connect() as conn, conn.begin():
        conn.execute(
            text(
                """
                INSERT INTO org_invites (
                    id, tenant_id, email, role, status, invite_token_hash,
                    invited_by_user_id, accepted_by_user_id, created_at,
                    updated_at, accepted_at, revoked_at, expires_at
                ) VALUES (
                    :id, :tenant_id, :email, 'admin', 'pending', :token_hash,
                    NULL, NULL, :now, :now, NULL, NULL, :expires_at
                )
                """
            ),
            {
                "id": invite_id,
                "tenant_id": tenant_id,
                "email": f"{tenant_id}@example.com",
                "token_hash": uuid4().hex * 2,
                "now": now,
                "expires_at": now + timedelta(days=14),
            },
        )
        _set_tenant(conn, tenant_id)
        conn.execute(
            text(
                """
                INSERT INTO email_deliveries (
                    id, tenant_id, kind, assessment_participant_id,
                    org_invite_id, recipient_email, subject, html_body,
                    text_body, status, provider_message_id, idempotency_key,
                    job_id, reserved_token_hash, reserved_token_expires_at,
                    attempts, last_error_class, last_error_detail, queued_at,
                    sent_at, delivered_at, created_at, updated_at
                ) VALUES (
                    :id, :tenant_id, 'org_invite', NULL, :org_invite_id,
                    :recipient_email, 'Invite', '<p>Invite</p>', 'Invite',
                    'sent', :provider_message_id, :idempotency_key, NULL,
                    :reserved_token_hash, NULL, 1, NULL, NULL, :now, :now,
                    NULL, :now, :now
                )
                """
            ),
            {
                "id": delivery_id,
                "tenant_id": tenant_id,
                "org_invite_id": invite_id,
                "recipient_email": f"{tenant_id}@example.com",
                "provider_message_id": provider_message_id,
                "idempotency_key": f"org_invite/{delivery_id}",
                "reserved_token_hash": "a" * 64,
                "now": now,
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO email_delivery_events (
                    id, tenant_id, delivery_id, event_type, occurred_at,
                    svix_id, payload, created_at
                ) VALUES (
                    :id, :tenant_id, :delivery_id, 'sent', :now,
                    :svix_id, '{}'::json, :now
                )
                """
            ),
            {
                "id": event_id,
                "tenant_id": tenant_id,
                "delivery_id": delivery_id,
                "svix_id": svix_id,
                "now": now,
            },
        )
    return delivery_id, event_id


def test_email_delivery_and_event_rows_are_tenant_isolated(
    owner_engine: Engine,
    runtime_engine: Engine,
) -> None:
    delivery_a, event_a = _seed_org_delivery(
        owner_engine,
        tenant_id=f"tenant-a-{uuid4()}",
        provider_message_id=f"msg-a-{uuid4()}",
        svix_id=f"svix-a-{uuid4()}",
    )
    delivery_b, event_b = _seed_org_delivery(
        owner_engine,
        tenant_id=f"tenant-b-{uuid4()}",
        provider_message_id=f"msg-b-{uuid4()}",
        svix_id=f"svix-b-{uuid4()}",
    )

    tenant_a = None
    with owner_engine.connect() as conn, conn.begin():
        tenant_a = conn.execute(
            text("SELECT tenant_id FROM email_deliveries WHERE id = :id"),
            {"id": delivery_a},
        ).scalar_one()

    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, tenant_a)
        delivery_ids = set(
            conn.execute(text("SELECT id FROM email_deliveries")).scalars()
        )
        event_ids = set(
            conn.execute(text("SELECT id FROM email_delivery_events")).scalars()
        )

    assert delivery_a in delivery_ids
    assert delivery_b not in delivery_ids
    assert event_a in event_ids
    assert event_b not in event_ids


def test_email_delivery_tables_fail_closed_without_tenant_guc(
    owner_engine: Engine,
    runtime_engine: Engine,
) -> None:
    _seed_org_delivery(
        owner_engine,
        tenant_id=f"tenant-missing-{uuid4()}",
        provider_message_id=f"msg-missing-{uuid4()}",
        svix_id=f"svix-missing-{uuid4()}",
    )

    with runtime_engine.connect() as conn, conn.begin():
        assert conn.execute(text("SELECT id FROM email_deliveries")).all() == []
        assert conn.execute(text("SELECT id FROM email_delivery_events")).all() == []


def test_email_delivery_wrong_tenant_insert_is_rejected(
    owner_engine: Engine,
    runtime_engine: Engine,
) -> None:
    now = datetime.now(timezone.utc)
    delivery_id = str(uuid4())
    invite_id = str(uuid4())
    tenant_b = f"tenant-b-{uuid4()}"
    with owner_engine.connect() as conn, conn.begin():
        conn.execute(
            text(
                """
                INSERT INTO org_invites (
                    id, tenant_id, email, role, status, invite_token_hash,
                    invited_by_user_id, accepted_by_user_id, created_at,
                    updated_at, accepted_at, revoked_at, expires_at
                ) VALUES (
                    :id, :tenant_id, :email, 'admin', 'pending', :token_hash,
                    NULL, NULL, :now, :now, NULL, NULL, :expires_at
                )
                """
            ),
            {
                "id": invite_id,
                "tenant_id": tenant_b,
                "email": f"{tenant_b}@example.com",
                "token_hash": uuid4().hex * 2,
                "now": now,
                "expires_at": now + timedelta(days=14),
            },
        )

    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, "tenant-a")
        with pytest.raises(DBAPIError) as raised:
            conn.execute(
                text(
                    """
                    INSERT INTO email_deliveries (
                        id, tenant_id, kind, assessment_participant_id,
                        org_invite_id, recipient_email, status,
                        idempotency_key, reserved_token_hash, attempts,
                        queued_at, created_at, updated_at
                    ) VALUES (
                        :id, :tenant_id, 'org_invite', NULL, :org_invite_id,
                        'person@example.com', 'queued', :idempotency_key,
                        :reserved_token_hash, 0, :now, :now, :now
                    )
                    """
                ),
                {
                    "id": delivery_id,
                    "tenant_id": tenant_b,
                    "org_invite_id": invite_id,
                    "idempotency_key": f"org_invite/{delivery_id}",
                    "reserved_token_hash": "a" * 64,
                    "now": now,
                },
            )

    assert getattr(raised.value.orig, "sqlstate", None) == "42501"
    assert 'row-level security policy for table "email_deliveries"' in str(
        raised.value.orig
    )


def test_org_invite_delivery_reference_is_logical_across_identity_plane(
    runtime_engine: Engine,
) -> None:
    tenant_id = f"tenant-logical-invite-{uuid4()}"
    delivery_id = str(uuid4())
    org_invite_id = str(uuid4())
    now = datetime.now(timezone.utc)

    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, tenant_id)
        conn.execute(
            text(
                """
                INSERT INTO email_deliveries (
                    id, tenant_id, kind, assessment_participant_id,
                    org_invite_id, recipient_email, status, idempotency_key,
                    reserved_token_hash, attempts, queued_at, created_at,
                    updated_at
                ) VALUES (
                    :id, :tenant_id, 'org_invite', NULL, :org_invite_id,
                    'person@example.com', 'queued', :idempotency_key,
                    :reserved_token_hash, 0, :now, :now, :now
                )
                """
            ),
            {
                "id": delivery_id,
                "tenant_id": tenant_id,
                "org_invite_id": org_invite_id,
                "idempotency_key": f"org_invite/{delivery_id}",
                "reserved_token_hash": "a" * 64,
                "now": now,
            },
        )
        linked_id = conn.execute(
            text(
                "SELECT org_invite_id FROM email_deliveries WHERE id = :id"
            ),
            {"id": delivery_id},
        ).scalar_one()

    assert linked_id == org_invite_id


def test_event_composite_fk_rejects_cross_tenant_delivery_link(
    owner_engine: Engine,
    runtime_engine: Engine,
) -> None:
    delivery_b, _ = _seed_org_delivery(
        owner_engine,
        tenant_id=f"tenant-b-{uuid4()}",
        provider_message_id=f"msg-b-{uuid4()}",
        svix_id=f"svix-b-{uuid4()}",
    )
    now = datetime.now(timezone.utc)

    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, "tenant-a")
        with pytest.raises(IntegrityError) as raised:
            conn.execute(
                text(
                    """
                    INSERT INTO email_delivery_events (
                        id, tenant_id, delivery_id, event_type, occurred_at,
                        svix_id, payload, created_at
                    ) VALUES (
                        :id, 'tenant-a', :delivery_id, 'delivered', :now,
                        :svix_id, '{}'::json, :now
                    )
                    """
                ),
                {
                    "id": str(uuid4()),
                    "delivery_id": delivery_b,
                    "svix_id": f"svix-cross-{uuid4()}",
                    "now": now,
                },
            )

    assert getattr(raised.value.orig, "sqlstate", None) == "23503"
    assert (
        raised.value.orig.diag.constraint_name
        == "fk_email_delivery_events_delivery_tenant"
    )


def test_svix_id_and_provider_message_id_are_globally_unique(
    owner_engine: Engine,
) -> None:
    shared_message_id = f"msg-shared-{uuid4()}"
    shared_svix_id = f"svix-shared-{uuid4()}"
    _seed_org_delivery(
        owner_engine,
        tenant_id=f"tenant-a-{uuid4()}",
        provider_message_id=shared_message_id,
        svix_id=shared_svix_id,
    )

    tenant_b = f"tenant-b-{uuid4()}"
    other_svix_id = f"svix-other-{uuid4()}"
    with pytest.raises(DBAPIError) as provider_message_error:
        _seed_org_delivery(
            owner_engine,
            tenant_id=tenant_b,
            provider_message_id=shared_message_id,
            svix_id=other_svix_id,
        )

    assert getattr(provider_message_error.value.orig, "sqlstate", None) == "23505"
    assert (
        provider_message_error.value.orig.diag.constraint_name
        == "uq_email_deliveries_provider_message_id"
    )

    tenant_c = f"tenant-c-{uuid4()}"
    other_message_id = f"msg-other-{uuid4()}"
    with pytest.raises(DBAPIError) as svix_error:
        _seed_org_delivery(
            owner_engine,
            tenant_id=tenant_c,
            provider_message_id=other_message_id,
            svix_id=shared_svix_id,
        )

    assert getattr(svix_error.value.orig, "sqlstate", None) == "23505"
    assert (
        svix_error.value.orig.diag.constraint_name
        == "uq_email_delivery_events_svix_id"
    )


def test_verified_provider_message_guc_allows_only_matching_delivery_lookup(
    owner_engine: Engine,
    runtime_engine: Engine,
) -> None:
    provider_message_id = f"msg-lookup-{uuid4()}"
    delivery_id, _ = _seed_org_delivery(
        owner_engine,
        tenant_id=f"tenant-lookup-{uuid4()}",
        provider_message_id=provider_message_id,
        svix_id=f"svix-lookup-{uuid4()}",
    )

    with runtime_engine.connect() as conn, conn.begin():
        conn.execute(
            text(
                "SELECT set_config("
                "'app.resend_provider_message_id', :value, true"
                ")"
            ),
            {"value": provider_message_id},
        )
        rows = conn.execute(
            text("SELECT id FROM email_deliveries")
        ).scalars().all()
        assert rows == [delivery_id]

    with runtime_engine.connect() as conn, conn.begin():
        conn.execute(
            text(
                "SELECT set_config("
                "'app.resend_provider_message_id', :value, true"
                ")"
            ),
            {"value": f"unknown-{uuid4()}"},
        )
        assert conn.execute(text("SELECT id FROM email_deliveries")).all() == []
