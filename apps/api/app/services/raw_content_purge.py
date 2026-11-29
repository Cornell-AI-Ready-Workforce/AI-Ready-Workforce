"""The raw-content purge of expired opted-in sessions (WS10 A2)."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from app.core.security import UserContext
from app.db.llm_call_records import (
    count_retained_raw_bodies_for_session,
    purge_raw_bodies_for_session,
)
from app.db.router import get_session_for_tenant
from app.repositories.audit import audit
from app.repositories.raw_content_clears import (
    append_purge_event,
    clear_deliverables,
    clear_oral_responses,
    count_retained_revisions,
    has_purge_event,
    lock_purge_session,
    purge_feedback_chat_text,
    retained_deliverables,
    retained_oral_responses,
)
from app.repositories.runtime import session_repository
from app.repositories.session_writes import clear_final_response
from app.repositories.sql_store_domains.workspace_artifacts import purge_revision_content
from app.repositories.sql_store_domains.workspace_context import purge_context_quotes
from app.repositories.store import store
from app.schemas.audit import AuditLog
from app.schemas.retention import PurgeExpiredSessionProof
from app.schemas.sessions import Session
from app.services.admin_policy import get_policy
from app.services.raw_content_retention import (
    html_surface_event_has_raw_content,
    purge_feedback_content,
    purge_is_within_retention_floor,
)
from app.services.workspace_dictation import purge_workspace_dictation_recordings

logger = logging.getLogger("aiw.raw_content_purge")


class RawContentPurgeIncomplete(RuntimeError):
    """A session failed or the run audit row was not written; the other sessions committed."""

    def __init__(self, purge_run_id: str, failed_session_ids: list[str], *, audit_recorded: bool) -> None:
        super().__init__("raw_content_purge_incomplete")
        self.purge_run_id = purge_run_id
        self.failed_session_ids = failed_session_ids
        self.audit_recorded = audit_recorded


def _retained_deliverables(session_id: str) -> list[tuple[str, dict]]:
    return [
        (row["id"], row)
        for row in store.session_deliverables.values_where(session_id=session_id)
        if row.get("session_id") == session_id
        and row.get("raw_content_retained", True) is True
        and (bool(str(row.get("content_markdown") or "").strip()) or bool(row.get("content_json")))
    ]


def _retained_oral_responses(session_id: str) -> list[tuple[str, dict]]:
    return [
        (row["id"], row)
        for row in store.session_oral_responses.values_where(session_id=session_id)
        if row.get("session_id") == session_id
        and (
            bool(str(row.get("transcript_text") or "").strip())
            or bool(row.get("audio_blob_b64"))
            or row.get("audio_retained") is True
        )
    ]


def _retained_workspace_dictation_recordings(
    session_id: str,
) -> list[tuple[str, dict]]:
    return [
        (row["receipt_id"], row)
        for row in store.workspace_dictation_recordings.values_where(session_id=session_id)
        if row.get("session_id") == session_id
        and (
            bool(str(row.get("transcript_text") or "").strip())
            or bool(row.get("audio_bytes"))
            or row.get("audio_retained") is True
        )
    ]


def _retained_artifact_revisions(session_id: str) -> list[tuple[str, dict]]:
    return [
        (row["revision_id"], row)
        for row in store.candidate_workspace_artifact_revisions.values_where(session_id=session_id)
        if row.get("session_id") == session_id and row.get("content") is not None
    ]


def _remaining_raw_content_fields(session: Session) -> list[str]:
    session_payload = session.model_dump(mode="json")
    session_id = str(session.id)
    remaining: list[str] = []
    with get_session_for_tenant(session.tenant_id) as db:
        feedback_retained = purge_feedback_content(db, tenant_id=session.tenant_id, session_id=session_id, dry_run=True)[0]
        llm_call_bodies_retained = count_retained_raw_bodies_for_session(
            db, tenant_id=session.tenant_id, session_id=session_id)
        chat_messages_retained = purge_feedback_chat_text(
            db, tenant_id=session.tenant_id, session_id=session_id, dry_run=True)
    if feedback_retained:
        remaining.append("session.feedback_instance_content")
    if session_payload.get("final_response") not in (None, ""):
        remaining.append("session.final_response")
    remaining.extend(f"deliverable.{deliverable_id}" for deliverable_id, _row in _retained_deliverables(session_id))
    remaining.extend(f"oral_response.{oral_response_id}" for oral_response_id, _row in _retained_oral_responses(session_id))
    remaining.extend(
        f"workspace_dictation_recording.{receipt_id}"
        for receipt_id, _row in _retained_workspace_dictation_recordings(
            session_id
        )
    )
    remaining.extend(
        f"artifact_revision.{revision_id}"
        for revision_id, _row in _retained_artifact_revisions(session_id)
    )
    remaining.extend(
        f"context_item.{context_item_id}"
        for context_item_id in store.purge_candidate_workspace_context_quotes(
            tenant_id=session.tenant_id, session_id=session_id, dry_run=True)
    )
    remaining.extend(
        f"event.html_surface_submitted.{index}"
        for index, event in enumerate(session_repository.list_events(session.id))
        if html_surface_event_has_raw_content(event)
    )
    remaining.extend(f"llm_call_record.{index}" for index in range(llm_call_bodies_retained))
    remaining.extend(f"feedback_chat_message.{index}" for index in range(chat_messages_retained))
    return remaining


def _proof(session_id: str, *, expires_at: datetime, ttl_days: int, cleared: dict[str, Any],
           remaining: list[str] | None) -> PurgeExpiredSessionProof:
    return PurgeExpiredSessionProof(
        session_id=session_id,
        expired_at=expires_at,
        retention_ttl_days=ttl_days,
        final_response_purged=cleared["final_response"],
        deliverables_purged=cleared["deliverables"],
        oral_responses_purged=cleared["oral_responses"],
        workspace_dictation_recordings_purged=cleared["workspace_dictation_recordings"],
        artifact_revisions_purged=cleared["artifact_revisions"],
        context_quotes_purged=cleared["context_quotes"],
        # Append-only retention never mutates event payloads.
        event_payloads_purged=0,
        llm_call_bodies_purged=cleared["llm_call_bodies"],
        feedback_instances_purged=cleared["feedback_instances"],
        feedback_chat_messages_purged=cleared["feedback_chat_messages"],
        post_purge_verified=remaining is not None and not remaining,
        remaining_raw_content_fields=remaining or [],
    )


def _preview_session(session: Session, *, expires_at: datetime, ttl_days: int) -> PurgeExpiredSessionProof | None:
    """Dry run: count what a purge would clear, without a write.

    The feedback count locks the session row FOR UPDATE until its read transaction closes.
    """
    session_id, tenant_id = str(session.id), session.tenant_id
    deliverables = _retained_deliverables(session_id)
    oral_responses = _retained_oral_responses(session_id)
    dictation_recordings = _retained_workspace_dictation_recordings(session_id)
    revisions = _retained_artifact_revisions(session_id)
    context_quotes = store.purge_candidate_workspace_context_quotes(
        tenant_id=tenant_id, session_id=session_id, dry_run=True)
    with get_session_for_tenant(tenant_id) as db:
        llm_call_bodies = count_retained_raw_bodies_for_session(db, tenant_id=tenant_id, session_id=session_id)
        feedback_content, feedback_instances = purge_feedback_content(
            db, tenant_id=tenant_id, session_id=session_id, dry_run=True)
        chat_messages = purge_feedback_chat_text(db, tenant_id=tenant_id, session_id=session_id, dry_run=True)
    has_final_response = session.model_dump(mode="json").get("final_response") not in (None, "")
    if not (has_final_response or deliverables or oral_responses or dictation_recordings or revisions
            or context_quotes or llm_call_bodies or feedback_content or chat_messages):
        return None
    cleared = {
        "final_response": has_final_response, "deliverables": len(deliverables),
        "oral_responses": len(oral_responses), "workspace_dictation_recordings": len(dictation_recordings),
        "artifact_revisions": len(revisions), "context_quotes": len(context_quotes),
        "llm_call_bodies": llm_call_bodies, "feedback_instances": feedback_instances,
        "feedback_chat_messages": chat_messages,
    }
    return _proof(session_id, expires_at=expires_at, ttl_days=ttl_days, cleared=cleared, remaining=None)


def _purge_session(
    user: UserContext, session: Session, *, purge_run_id: str, expires_at: datetime, ttl_days: int, now: datetime,
) -> PurgeExpiredSessionProof | None:
    """Clear one session's raw content, set its marker, append the event and the audit receipt in one transaction.

    The session row lock comes first, so every store read below sees the state the clears change. A session whose
    marker is set but that has no raw_content_purged event (a purge that crashed before this transaction existed)
    gets its event and receipt; the counts report only what this transaction clears.
    """
    session_id, tenant_id = str(session.id), user.tenant_id
    with get_session_for_tenant(tenant_id) as db:
        locked = lock_purge_session(db, tenant_id=tenant_id, session_id=session_id)
        if locked is None:
            return None
        has_final_response = locked.final_response not in (None, "")
        deliverables = retained_deliverables(db, tenant_id=tenant_id, session_id=session_id)
        oral_responses = retained_oral_responses(db, tenant_id=tenant_id, session_id=session_id)
        dictation_recordings, marker_created = purge_workspace_dictation_recordings(
            db, tenant_id=tenant_id, session_id=session_id, purged_at=now)
        revisions = count_retained_revisions(db, tenant_id=tenant_id, session_id=session_id)
        context_quotes = purge_context_quotes(db, tenant_id=tenant_id, session_id=session_id, dry_run=True)
        llm_call_bodies = count_retained_raw_bodies_for_session(db, tenant_id=tenant_id, session_id=session_id)
        feedback_content, feedback_instances = purge_feedback_content(db, tenant_id=tenant_id, session_id=session_id)
        chat_messages = purge_feedback_chat_text(db, tenant_id=tenant_id, session_id=session_id, dry_run=True)
        if not (has_final_response or deliverables or oral_responses or dictation_recordings or marker_created
                or revisions or context_quotes or llm_call_bodies or feedback_content
                or chat_messages) and has_purge_event(db, tenant_id=tenant_id, session_id=session_id):
            return None  # Already purged; closing the session rolls back the no-op writes.

        clear_final_response(db, session_id=session_id, tenant_id=tenant_id, at=now)
        content_stores: list[dict[str, str]] = []
        if feedback_content:
            content_stores.append({"store": "sessions", "key": session_id, "field": "feedback_instance_content"})
        if has_final_response:
            content_stores.append({"store": "sessions", "key": session_id, "field": "final_response"})
        if marker_created:
            content_stores.append({"store": "sessions", "key": session_id, "field": "raw_content_purged_at"})
        clear_deliverables(deliverables, at=now)
        content_stores.extend({"store": "deliverables", "key": str(row.id)} for row in deliverables)
        clear_oral_responses(oral_responses, at=now)
        content_stores.extend({"store": "oral_responses", "key": str(row.id)} for row in oral_responses)
        if dictation_recordings:
            content_stores.append(
                {"store": "workspace_dictation_recordings", "key": session_id, "field": "audio_bytes,transcript_text"})
        llm_call_bodies_purged = purge_raw_bodies_for_session(db, tenant_id=tenant_id, session_id=session_id)
        if llm_call_bodies_purged:
            content_stores.append(
                {"store": "llm_call_records", "key": session_id, "field": "raw_response_body,thought_heading"})
        artifact_revisions_purged = purge_revision_content(
            db, tenant_id=tenant_id, session_id=session_id, purged_at=now)
        if artifact_revisions_purged:
            content_stores.append(
                {"store": "candidate_workspace_artifact_revisions", "key": session_id, "field": "content"})
        context_quotes = purge_context_quotes(db, tenant_id=tenant_id, session_id=session_id)
        if context_quotes:
            content_stores.append(
                {"store": "candidate_workspace_context_items", "key": session_id, "field": "segments.quote"})
        chat_messages_purged = purge_feedback_chat_text(db, tenant_id=tenant_id, session_id=session_id)
        if chat_messages_purged:
            content_stores.append({"store": "feedback_chat_messages", "key": session_id, "field": "text"})
        cleared = {
            "final_response": has_final_response, "deliverables": len(deliverables),
            "oral_responses": len(oral_responses), "workspace_dictation_recordings": dictation_recordings,
            "artifact_revisions": artifact_revisions_purged, "context_quotes": len(context_quotes),
            "llm_call_bodies": llm_call_bodies_purged, "feedback_instances": feedback_instances,
            "feedback_chat_messages": chat_messages_purged,
        }
        payload = {"purge_run_id": purge_run_id, "retention_ttl_days": ttl_days,
                   "expired_at": expires_at.isoformat(), "cleared": cleared, "content_stores": content_stores}
        # Append-only: record the purge as a fact on the stream. Prior event
        # rows are never rewritten; this is the only event the purge writes.
        append_purge_event(db, tenant_id=tenant_id, session_id=session_id, payload=payload)
        store.audit_logs.append_in_session(db, AuditLog(
            tenant_id=tenant_id, actor_role=user.role, action="raw_content_purged", resource_type="session",
            resource_id=session_id, metadata=payload,
        ).model_dump(mode="json"))
        db.commit()
    verified_session = session_repository.get_session(session.id) or session
    return _proof(session_id, expires_at=expires_at, ttl_days=ttl_days,
                  cleared={**cleared, "artifact_revisions": revisions},
                  remaining=_remaining_raw_content_fields(verified_session))


def run_raw_content_purge(user: UserContext, *, dry_run: bool) -> tuple[str, list[PurgeExpiredSessionProof]]:
    """Purge the expired opted-in sessions of the user's tenant; return the run id and per-session proof.

    Each session commits or rolls back on its own. A failed session is logged by id and exception class only, the
    run continues, and RawContentPurgeIncomplete raises after the run audit row records the failed ids. A failed run
    audit row write also raises RawContentPurgeIncomplete, with audit_recorded False.
    """
    now = datetime.now(timezone.utc)
    purge_run_id = str(uuid4())
    proof: list[PurgeExpiredSessionProof] = []
    failed_errors: dict[str, str] = {}

    # Keep raw content through the configured floor date (WS10 A2). The purge clears
    # nothing and appends no raw_content_purged event while the floor holds.
    if purge_is_within_retention_floor(now):
        audit(
            user,
            "purge_expired",
            "session_raw_content",
            user.tenant_id,
            {
                "purge_run_id": purge_run_id,
                "purged_sessions": 0,
                "purged_session_ids": [],
                "proof": [],
                "dry_run": dry_run,
                "held_by_retention_floor": True,
            },
        )
        return purge_run_id, proof

    policy = get_policy(user.tenant_id)

    for session in session_repository.list_sessions(user.tenant_id):
        session_payload = session.model_dump(mode="json")
        if not session_payload.get("policy", {}).get("raw_content_opt_in", policy.raw_content_default_opt_in):
            continue

        ttl_days = int(session_payload.get("policy", {}).get("retention_ttl_days", policy.default_retention_ttl_days))
        created_at = datetime.fromisoformat(session_payload["created_at"])
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        expires_at = created_at + timedelta(days=ttl_days)
        if now < expires_at:
            continue

        try:
            item = (
                _preview_session(session, expires_at=expires_at, ttl_days=ttl_days)
                if dry_run
                else _purge_session(user, session, purge_run_id=purge_run_id, expires_at=expires_at,
                                    ttl_days=ttl_days, now=now)
            )
        except Exception as exc:  # One session's failure must not block the tenant's other sessions.
            # The exception text can quote row content or bound parameters; record the class name only.
            failed_errors[str(session.id)] = type(exc).__name__
            logger.error("raw_content_purge_session_failed", extra={
                "tenant_id": user.tenant_id, "session_id": str(session.id), "error_type": type(exc).__name__})
            continue
        if item is not None:
            proof.append(item)

    audit_recorded = True
    try:
        audit(
            user,
            "purge_expired",
            "session_raw_content",
            user.tenant_id,
            {
                "purge_run_id": purge_run_id,
                "purged_sessions": len(proof),
                "purged_session_ids": [item.session_id for item in proof],
                "proof": [item.model_dump(mode="json") for item in proof],
                "dry_run": dry_run,
                "incomplete": bool(failed_errors),
                "failed_session_ids": list(failed_errors),
                "failed_error_types": failed_errors,
            },
        )
    except Exception as exc:  # The caller must still get the run id and the failed ids.
        audit_recorded = False
        logger.error("raw_content_purge_run_audit_failed", extra={
            "tenant_id": user.tenant_id, "purge_run_id": purge_run_id, "error_type": type(exc).__name__})
    if failed_errors or not audit_recorded:
        raise RawContentPurgeIncomplete(purge_run_id, list(failed_errors), audit_recorded=audit_recorded)
    return purge_run_id, proof
