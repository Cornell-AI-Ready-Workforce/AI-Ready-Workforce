"""WS10 A5: Postgres RLS coverage for employer-session projections."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

from tests_tenancy_postgres.test_rls_isolation import _seed_session, _set_tenant


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def _seed_employer_session_view(
    owner_engine: Engine,
    *,
    tenant_id: str,
    session_id: str,
    candidate_label: str,
) -> None:
    now = datetime.now(timezone.utc)
    with owner_engine.connect() as conn, conn.begin():
        _set_tenant(conn, tenant_id)
        conn.execute(
            text(
                """
                INSERT INTO employer_session_views (
                    session_id, tenant_id, payload, projection_version,
                    stream_position, created_at, updated_at
                ) VALUES (
                    :session_id, :tenant_id,
                    json_build_object(
                        'candidate_label', CAST(:candidate_label AS text)
                    ),
                    '1.0.0', 1, :now, :now
                )
                """
            ),
            {
                "session_id": session_id,
                "tenant_id": tenant_id,
                "candidate_label": candidate_label,
                "now": now,
            },
        )


def test_employer_session_views_reject_and_hide_cross_tenant_access(
    owner_engine: Engine,
    runtime_engine: Engine,
) -> None:
    suffix = uuid4().hex[:8]
    tenant_a = f"tenant_esv_a_{suffix}"
    tenant_b = f"tenant_esv_b_{suffix}"
    session_a = _seed_session(owner_engine, tenant_a)
    session_b = _seed_session(owner_engine, tenant_b)
    _seed_employer_session_view(
        owner_engine,
        tenant_id=tenant_a,
        session_id=session_a,
        candidate_label="Candidate A",
    )

    now = datetime.now(timezone.utc)
    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, tenant_a)
        with pytest.raises(DBAPIError) as raised:
            conn.execute(
                text(
                    """
                    INSERT INTO employer_session_views (
                        session_id, tenant_id, payload, projection_version,
                        stream_position, created_at, updated_at
                    ) VALUES (
                        :session_id, :tenant_id, '{}'::json, '1.0.0',
                        1, :now, :now
                    )
                    """
                ),
                {
                    "session_id": session_b,
                    "tenant_id": tenant_b,
                    "now": now,
                },
            )

    assert getattr(raised.value.orig, "sqlstate", None) == "42501"
    assert 'row-level security policy for table "employer_session_views"' in str(
        raised.value.orig
    )

    _seed_employer_session_view(
        owner_engine,
        tenant_id=tenant_b,
        session_id=session_b,
        candidate_label="Candidate B",
    )

    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, tenant_a)
        visible = conn.execute(
            text(
                "SELECT session_id FROM employer_session_views "
                "WHERE session_id IN (:session_a, :session_b)"
            ),
            {"session_a": session_a, "session_b": session_b},
        ).scalars().all()
        cross_update = conn.execute(
            text(
                "UPDATE employer_session_views SET payload = '{}'::json "
                "WHERE session_id = :session_id"
            ),
            {"session_id": session_b},
        )
        cross_delete = conn.execute(
            text("DELETE FROM employer_session_views WHERE session_id = :session_id"),
            {"session_id": session_b},
        )

    assert visible == [session_a]
    assert cross_update.rowcount == 0
    assert cross_delete.rowcount == 0


def test_employer_session_views_fail_closed_without_tenant_guc(
    owner_engine: Engine,
    runtime_engine: Engine,
) -> None:
    tenant_id = f"tenant_esv_gucless_{uuid4().hex[:8]}"
    session_id = _seed_session(owner_engine, tenant_id)
    _seed_employer_session_view(
        owner_engine,
        tenant_id=tenant_id,
        session_id=session_id,
        candidate_label="Hidden without tenant context",
    )

    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, None)
        rows = conn.execute(
            text(
                "SELECT session_id FROM employer_session_views "
                "WHERE session_id = :session_id"
            ),
            {"session_id": session_id},
        ).all()

    assert rows == []
