from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError

from app.models.sessions import WorkspaceDictationRecordingModel


def _recording(*, receipt_id: str, audio_sha256: str) -> dict[str, object]:
    now = datetime.now(timezone.utc)
    return {
        "receipt_id": receipt_id,
        "tenant_id": "tenant_a",
        "session_id": "session_a",
        "status": "uploaded",
        "mime_type": "audio/webm",
        "duration_ms": 1000,
        "size_bytes": 5,
        "audio_sha256": audio_sha256,
        "transcript_text": None,
        "transcript_sha256": None,
        "provider": "openai",
        "model": "gpt-4o-mini-transcribe",
        "provider_request_id": None,
        "error_code": None,
        "audio_retained": False,
        "audio_bytes": None,
        "raw_content_purged_at": None,
        "created_at": now,
        "updated_at": now,
    }


def test_workspace_dictation_hash_constraint_is_sqlite_compatible_and_enforced() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    try:
        table = WorkspaceDictationRecordingModel.__table__
        table.create(engine)

        with engine.begin() as connection:
            connection.execute(
                table.insert(),
                _recording(receipt_id="valid", audio_sha256="a" * 64),
            )

        with pytest.raises(IntegrityError):
            with engine.begin() as connection:
                connection.execute(
                    table.insert(),
                    _recording(receipt_id="invalid", audio_sha256="short"),
                )
    finally:
        engine.dispose()
