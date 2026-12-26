from __future__ import annotations

import hashlib
import logging
import time
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from sqlalchemy import and_, case, or_, select, update

from app.db.router import get_session_for_tenant
from app.events.timebox import PAUSE_EVENTS
from app.models.sessions import SessionModel, WorkspaceDictationRecordingModel
from app.providers.model_catalog import TRANSCRIPTION_MODEL_ID
from app.schemas.sessions import Session
from app.services.candidate_session_access import refuse_paused_append
from app.services.oral_responses import transcribe_oral_response
from app.repositories.runtime import session_repository
from app.repositories.session_reads import lock_session


WorkspaceDictationMode = Literal["off", "internal_test", "participant"]

MAX_DICTATION_BYTES = 8 * 1024 * 1024
MAX_DICTATION_DURATION_MS = 120_000
ALLOWED_DICTATION_MEDIA_TYPES = frozenset(
    {
        "audio/mp4",
        "audio/mpeg",
        "audio/ogg",
        "audio/wav",
        "audio/webm",
        "audio/x-wav",
    }
)
DICTATION_PROVIDER = "litellm"
logger = logging.getLogger("aiw.workspace_dictation")


class WorkspaceDictationError(RuntimeError):
    pass


def _create_recording(
    *,
    tenant_id: str,
    session_id: str,
    receipt_id: str,
    mime_type: str,
    duration_ms: int,
    audio_bytes: bytes,
    audio_sha256: str,
    model: str,
    raw_content_retained: bool,
    now: datetime,
) -> bool:
    with get_session_for_tenant(tenant_id) as db:
        session = lock_session(db, tenant_id, session_id)
        if session is None:
            raise WorkspaceDictationError(
                "workspace_dictation_recording_unavailable"
            )
        policy = session.policy if isinstance(session.policy, dict) else {}
        retain_raw = bool(
            raw_content_retained
            and policy.get("raw_content_opt_in")
            and session.raw_content_purged_at is None
        )
        db.add(
            WorkspaceDictationRecordingModel(
                receipt_id=receipt_id,
                tenant_id=tenant_id,
                session_id=session_id,
                status="uploaded",
                mime_type=mime_type,
                duration_ms=duration_ms,
                size_bytes=len(audio_bytes),
                audio_sha256=audio_sha256,
                transcript_text=None,
                transcript_sha256=None,
                provider=DICTATION_PROVIDER,
                model=model,
                provider_request_id=None,
                error_code=None,
                audio_retained=retain_raw,
                audio_bytes=audio_bytes if retain_raw else None,
                raw_content_purged_at=None,
                created_at=now,
                updated_at=now,
            )
        )
        db.commit()
    return retain_raw


def _update_recording(
    *,
    tenant_id: str,
    receipt_id: str,
    values: dict[str, Any],
) -> bool:
    with get_session_for_tenant(tenant_id) as db:
        retention = db.execute(
            update(WorkspaceDictationRecordingModel)
            .where(
                WorkspaceDictationRecordingModel.tenant_id == tenant_id,
                WorkspaceDictationRecordingModel.receipt_id == receipt_id,
            )
            .values(**values)
            .returning(
                WorkspaceDictationRecordingModel.audio_retained,
                WorkspaceDictationRecordingModel.raw_content_purged_at,
            )
        ).one_or_none()
        if retention is None:
            raise RuntimeError("workspace_dictation_recording_missing")
        db.commit()
    return bool(retention.audio_retained and retention.raw_content_purged_at is None)


def purge_workspace_dictation_recordings(
    db: Any,
    *,
    tenant_id: str,
    session_id: str,
    purged_at: datetime,
) -> tuple[int, bool]:
    """Set the session purge marker and clear dictation content in the caller's transaction."""
    session = db.execute(
        select(SessionModel)
        .where(
            SessionModel.tenant_id == tenant_id,
            SessionModel.id == session_id,
        )
        .with_for_update()
    ).scalar_one_or_none()
    if session is None:
        return 0, False
    marker_created = session.raw_content_purged_at is None
    purge_marker = session.raw_content_purged_at or purged_at
    session.raw_content_purged_at = purge_marker
    cleared = db.execute(
        update(WorkspaceDictationRecordingModel)
        .where(
            WorkspaceDictationRecordingModel.tenant_id == tenant_id,
            WorkspaceDictationRecordingModel.session_id == session_id,
            or_(
                WorkspaceDictationRecordingModel.audio_retained.is_(True),
                WorkspaceDictationRecordingModel.audio_bytes.is_not(None),
                WorkspaceDictationRecordingModel.transcript_text.is_not(None),
            ),
        )
        .values(
            transcript_text=None,
            audio_bytes=None,
            audio_retained=False,
            raw_content_purged_at=purge_marker,
            updated_at=purged_at,
        )
    ).rowcount
    return max(0, int(cleared or 0)), marker_created


def _session_policy(session: Session | dict[str, Any]) -> dict[str, Any]:
    policy = session.policy if isinstance(session, Session) else session.get("policy")
    return policy if isinstance(policy, dict) else {}


def _session_is_preview(session: Session | dict[str, Any]) -> bool:
    return bool(
        session.is_preview
        if isinstance(session, Session)
        else session.get("is_preview")
    )


def effective_workspace_dictation_mode(
    session: Session | dict[str, Any],
) -> WorkspaceDictationMode:
    requested = _session_policy(session).get("dictation_mode")
    if requested == "internal_test" and _session_is_preview(session):
        return "internal_test"
    if requested == "participant" and not _session_is_preview(session):
        return "participant"
    return "off"


def validate_dictation_input(
    *,
    duration_ms: int,
    media_type: str,
    size_bytes: int,
) -> None:
    if duration_ms <= 0 or duration_ms > MAX_DICTATION_DURATION_MS:
        raise WorkspaceDictationError("workspace_dictation_duration_invalid")
    normalized_media_type = media_type.partition(";")[0].strip().lower()
    if normalized_media_type not in ALLOWED_DICTATION_MEDIA_TYPES:
        raise WorkspaceDictationError("workspace_dictation_media_type_invalid")
    if size_bytes <= 0:
        raise WorkspaceDictationError("workspace_dictation_empty")
    if size_bytes > MAX_DICTATION_BYTES:
        raise WorkspaceDictationError("workspace_dictation_too_large")


def transcribe_workspace_dictation(
    *,
    tenant_id: str,
    session_id: str,
    audio_bytes: bytes,
    media_type: str,
    duration_ms: int,
    raw_content_retained: bool,
) -> dict[str, str]:
    validate_dictation_input(
        duration_ms=duration_ms,
        media_type=media_type,
        size_bytes=len(audio_bytes),
    )
    receipt_id = str(uuid4())
    audio_sha256 = hashlib.sha256(audio_bytes).hexdigest()
    configured_model = TRANSCRIPTION_MODEL_ID
    now = datetime.now(timezone.utc)
    raw_content_retained = _create_recording(
        tenant_id=tenant_id,
        session_id=session_id,
        receipt_id=receipt_id,
        mime_type=media_type.partition(";")[0].strip().lower(),
        duration_ms=duration_ms,
        audio_bytes=audio_bytes,
        audio_sha256=audio_sha256,
        model=configured_model,
        raw_content_retained=raw_content_retained,
        now=now,
    )
    started = time.perf_counter_ns()
    try:
        result = transcribe_oral_response(
            audio_bytes,
            media_type,
            tenant_id=tenant_id,
            session_id=session_id,
            purpose="workspace_dictation",
        )
        provider_transcript = str(result.get("transcript_text") or "")
        transcript = provider_transcript.strip()
        model = str(result.get("transcription_model") or configured_model).strip()
        if not transcript or not model:
            raise RuntimeError("workspace_dictation_provider_output_invalid")
    except Exception as exc:
        latency_ms = max(
            1,
            int((time.perf_counter_ns() - started) / 1_000_000),
        )
        retained = _update_recording(
            tenant_id=tenant_id,
            receipt_id=receipt_id,
            values={
                "status": "failed",
                "error_code": "workspace_dictation_transcription_failed",
                "updated_at": datetime.now(timezone.utc),
            },
        )
        retention_state = (
            "raw_audio_retained" if retained else "raw_audio_not_retained"
        )
        logger.error(
            "workspace_dictation_transcription_failed",
            extra={"session_id": session_id, "error_type": type(exc).__name__},
        )
        session_repository.append_events(
            session_id,
            [
                {
                    "event_type": "workspace_dictation_failed",
                    "payload": {
                        "receipt_id": receipt_id,
                        "provider": DICTATION_PROVIDER,
                        "model": configured_model,
                        "audio_sha256": audio_sha256,
                        "duration_ms": duration_ms,
                        "size_bytes": len(audio_bytes),
                        "latency_ms": latency_ms,
                        "error_code": "workspace_dictation_transcription_failed",
                        "retention_state": retention_state,
                    },
                }
            ],
            producer="candidate_workspace",
            guard=refuse_paused_append,
            guard_event_types=PAUSE_EVENTS,
        )
        raise WorkspaceDictationError(
            "workspace_dictation_transcription_failed"
        ) from exc

    latency_ms = max(1, int((time.perf_counter_ns() - started) / 1_000_000))
    provider_request_id = result.get("request_id")
    transcript_sha256 = hashlib.sha256(provider_transcript.encode("utf-8")).hexdigest()
    retained = _update_recording(
        tenant_id=tenant_id,
        receipt_id=receipt_id,
        values={
            "status": "transcribed",
            "transcript_text": (
                case(
                    (
                        and_(
                            WorkspaceDictationRecordingModel.audio_retained.is_(
                                True
                            ),
                            WorkspaceDictationRecordingModel.raw_content_purged_at.is_(
                                None
                            ),
                        ),
                        provider_transcript,
                    ),
                    else_=None,
                )
                if raw_content_retained
                else None
            ),
            "transcript_sha256": transcript_sha256,
            "model": model,
            "provider_request_id": (
                str(provider_request_id) if provider_request_id else None
            ),
            "updated_at": datetime.now(timezone.utc),
        },
    )
    retention_state = (
        "raw_audio_retained" if retained else "raw_audio_not_retained"
    )
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "workspace_dictation_transcribed",
                "payload": {
                    "receipt_id": receipt_id,
                    "provider": DICTATION_PROVIDER,
                    "model": model,
                    "provider_request_id": (
                        str(provider_request_id) if provider_request_id else None
                    ),
                    "audio_sha256": audio_sha256,
                    "transcript_sha256": transcript_sha256,
                    "duration_ms": duration_ms,
                    "size_bytes": len(audio_bytes),
                    "latency_ms": latency_ms,
                    "retention_state": retention_state,
                },
            }
        ],
        producer="candidate_workspace",
        guard=refuse_paused_append,
        guard_event_types=PAUSE_EVENTS,
    )
    return {
        "transcript": transcript,
        "receipt_id": receipt_id,
        "provider": DICTATION_PROVIDER,
        "model": model,
        "retention_state": retention_state,
    }
