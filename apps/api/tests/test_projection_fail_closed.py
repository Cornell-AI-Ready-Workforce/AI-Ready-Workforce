"""Fail-closed coverage for malformed authoritative stream slices."""

from __future__ import annotations

from dataclasses import replace
from uuid import uuid4

import pytest

from app.projections import (
    StreamSlice,
    StreamSliceError,
    reviewer_thread,
    session_progress,
    stream_position_for,
)
from app.schemas.sessions import Session


def _empty_stream() -> StreamSlice:
    return StreamSlice(
        session_id="session-1",
        tenant_id="tenant-1",
        events=[],
        messages=[],
        artifact_revisions=[],
        change_sets=[],
        llm_call_records=[],
    )


def test_stream_position_rejects_incomplete_event_envelope() -> None:
    stream = replace(
        _empty_stream(),
        events=[{"stream_position": 1, "event_type": "submitted", "payload": {}}],
    )

    with pytest.raises(StreamSliceError, match="malformed_stream_event"):
        stream_position_for(stream)


def test_reviewer_thread_rejects_non_scalar_message_content() -> None:
    stream = replace(
        _empty_stream(),
        messages=[
            {
                "session_id": "session-1",
                "tenant_id": "tenant-1",
                "seq": 1,
                "role": "assistant",
                "body": {"hidden": "value"},
                "created_at": {"invalid": True},
            }
        ],
    )

    with pytest.raises(StreamSliceError, match="malformed_workspace_message"):
        reviewer_thread(stream)


def test_session_progress_rejects_incomplete_change_set_row() -> None:
    session = Session(
        tenant_id="tenant-1",
        task_family_id=uuid4(),
        candidate_id="candidate-1",
    )
    stream = replace(
        _empty_stream(),
        session_id=str(session.id),
        change_sets=[{"session_id": str(session.id), "tenant_id": "tenant-1"}],
    )

    with pytest.raises(StreamSliceError, match="malformed_change_set"):
        session_progress(stream, session=session)
