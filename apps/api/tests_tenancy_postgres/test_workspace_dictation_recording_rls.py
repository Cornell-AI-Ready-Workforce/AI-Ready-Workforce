"""Workspace composer recordings stay inside their owning tenant."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from tests_tenancy_postgres.test_rls_isolation import _seed_session, _set_tenant


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_workspace_dictation_recording_is_cross_tenant_invisible_and_session_cascaded(
    owner_engine: Engine,
    runtime_engine: Engine,
) -> None:
    session_id = _seed_session(owner_engine, "tenant_dictation_a")
    receipt_id = str(uuid4())
    now = datetime.now(timezone.utc)

    with runtime_engine.connect() as connection, connection.begin():
        _set_tenant(connection, "tenant_dictation_a")
        connection.execute(
            text(
                """
                INSERT INTO workspace_dictation_recordings (
                    receipt_id, tenant_id, session_id, status, mime_type,
                    duration_ms, size_bytes, audio_sha256, transcript_text,
                    transcript_sha256, provider, model, audio_retained,
                    audio_bytes, created_at, updated_at
                ) VALUES (
                    :receipt_id, 'tenant_dictation_a', :session_id,
                    'transcribed', 'audio/webm', 1000, 5, :audio_sha256,
                    'private transcript', :transcript_sha256, 'openai',
                    'test-transcriber', true, :audio_bytes, :now, :now
                )
                """
            ),
            {
                "receipt_id": receipt_id,
                "session_id": session_id,
                "audio_sha256": "a" * 64,
                "transcript_sha256": "b" * 64,
                "audio_bytes": b"audio",
                "now": now,
            },
        )

    with runtime_engine.connect() as connection, connection.begin():
        _set_tenant(connection, "tenant_dictation_b")
        assert (
            connection.execute(
                text("SELECT receipt_id FROM workspace_dictation_recordings WHERE receipt_id = :receipt_id"),
                {"receipt_id": receipt_id},
            ).all()
            == []
        )
        assert (
            connection.execute(
                text("UPDATE workspace_dictation_recordings SET status = 'failed' WHERE receipt_id = :receipt_id"),
                {"receipt_id": receipt_id},
            ).rowcount
            == 0
        )

    with runtime_engine.connect() as connection, connection.begin():
        _set_tenant(connection, "tenant_dictation_a")
        assert connection.execute(
            text("DELETE FROM sessions WHERE id = :session_id"),
            {"session_id": session_id},
        ).rowcount == 1
        assert connection.execute(
            text(
                "SELECT receipt_id FROM workspace_dictation_recordings "
                "WHERE receipt_id = :receipt_id"
            ),
            {"receipt_id": receipt_id},
        ).all() == []
