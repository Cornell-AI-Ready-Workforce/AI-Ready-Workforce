from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.core.config import get_settings
from app.schemas.sessions import EventItem


RAW_HTML_SUBMISSION_KEYS = ("outputs", "payload", "final_response")


def retention_floor() -> date | None:
    """Configured raw-content retention floor date, or ``None`` (WS10 A2 / Decision 2)."""
    raw = get_settings().raw_content_retention_floor
    if not raw:
        return None
    return date.fromisoformat(raw)


def purge_is_within_retention_floor(now: datetime) -> bool:
    """True while a configured floor holds the purge (retain through the floor date)."""
    floor = retention_floor()
    return floor is not None and now.date() <= floor


def _safe_payload_keys(value: Any) -> list[str]:
    if not isinstance(value, dict):
        return []
    return sorted(str(key) for key in value.keys())


def _text_lengths(value: Any) -> dict[str, int]:
    if not isinstance(value, dict):
        return {}
    return {
        str(key): len(item)
        for key, item in value.items()
        if isinstance(item, str)
    }


def _safe_string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return sorted(str(item) for item in value if isinstance(item, str))


def _safe_length_map(value: Any) -> dict[str, int]:
    if not isinstance(value, dict):
        return {}
    lengths: dict[str, int] = {}
    for key, item in value.items():
        if isinstance(item, bool) or not isinstance(item, int) or item < 0:
            continue
        lengths[str(key)] = item
    return lengths


def sanitized_html_surface_submission_payload(payload: dict[str, Any]) -> dict[str, Any]:
    outputs = payload.get("outputs")
    nested_payload = payload.get("payload")
    output_keys = _safe_payload_keys(outputs)
    output_text_lengths = _text_lengths(outputs)
    payload_keys = _safe_payload_keys(nested_payload)
    return {
        "source": payload.get("source"),
        "surface_id": payload.get("surface_id")
        or (nested_payload.get("surface_id") if isinstance(nested_payload, dict) else None),
        "html_surface_source_id": payload.get("html_surface_source_id"),
        "surface_message_type": payload.get("surface_message_type"),
        "stage_id": payload.get("stage_id"),
        "deliverable_id": payload.get("deliverable_id"),
        "output_keys": output_keys or _safe_string_list(payload.get("output_keys")),
        "output_text_lengths": output_text_lengths or _safe_length_map(payload.get("output_text_lengths")),
        "payload_keys": payload_keys or _safe_string_list(payload.get("payload_keys")),
    }


# Assessment-instrument metadata written server-side into assistant_message events.
# It labels which AI Assistant suggestions were deliberately unsupported — evidence for
# the evaluator and staff, and exactly what the candidate must never see.
EVALUATOR_ONLY_EVENT_PAYLOAD_KEYS = (
    "suggestion_manifest",
    "suggestion_manifest_error",
    "suggestion_unsupported_count",
    # context_added_to_chat: whether a source quote is in the source's static text (H16, reviewers only).
    "quote_verified",
)


def redact_evaluator_only_payload_keys(payload: dict[str, Any]) -> dict[str, Any]:
    if not any(key in payload for key in EVALUATOR_ONLY_EVENT_PAYLOAD_KEYS):
        return payload
    return {key: value for key, value in payload.items() if key not in EVALUATOR_ONLY_EVENT_PAYLOAD_KEYS}


def sanitize_event_payload_for_raw_content_policy(event: EventItem) -> EventItem:
    """Strip raw work-surface bodies before they ever enter the append-only stream.

    WS10 A2 content-by-reference: ``html_surface_submitted`` raw outputs are
    always reduced to derived metadata. The canonical submission body lives in
    the deliverable / ``final_response``
    stores (referenced by ``deliverable_submitted`` / ``final_response_captured``),
    which are separately purgeable.
    """
    if event.event_type != "html_surface_submitted":
        return event

    payload = event.payload if isinstance(event.payload, dict) else {}
    return EventItem(
        event_type=event.event_type,
        payload=sanitized_html_surface_submission_payload(payload),
    )


def html_surface_event_has_raw_content(event: dict[str, Any]) -> bool:
    if str(event.get("event_type", "")) != "html_surface_submitted":
        return False
    payload = event.get("payload")
    if not isinstance(payload, dict):
        return False
    for key in RAW_HTML_SUBMISSION_KEYS:
        value = payload.get(key)
        if isinstance(value, dict) and value:
            return True
        if isinstance(value, str) and value.strip():
            return True
    return False


def read_feedback_content(*, tenant_id: str, session_id: str, instance_id: str, db: Any = None) -> dict | None:
    from sqlalchemy import select
    from app.db.router import get_session_for_tenant
    from app.models.sessions import SessionModel

    if db is None:
        with get_session_for_tenant(tenant_id) as connection:
            return read_feedback_content(tenant_id=tenant_id, session_id=session_id, instance_id=instance_id, db=connection)
    row = db.scalar(select(SessionModel).where(SessionModel.id == session_id, SessionModel.tenant_id == tenant_id))
    if row is None or not row.policy.get("raw_content_opt_in", False) or row.raw_content_purged_at is not None:
        return None
    return (row.feedback_instance_content or {}).get(instance_id)


# L539: stored sessions of the retired moves scorer still hold moves content in this column; it is not a feedback
# instance. The version strings are stored values.
MOVES_CONTENT_VERSIONS = frozenset({"moves_content_v1", "moves_content_v2", "moves_content_v3"})


def purge_feedback_content(db: Any, *, tenant_id: str, session_id: str, dry_run: bool = False) -> tuple[int, int]:
    """Count the session's feedback content and clear it unless dry_run; the caller owns the transaction."""
    from sqlalchemy import select
    from app.models.sessions import SessionModel

    row = db.scalar(select(SessionModel).where(SessionModel.id == session_id, SessionModel.tenant_id == tenant_id).with_for_update())
    if not dry_run:
        from app.services.steps_checkpoint_store import clear
        clear(db, tenant_id=tenant_id, session_id=session_id)
    contents = row.feedback_instance_content or {} if row is not None else {}
    feedback_count = sum(content.get('version') not in MOVES_CONTENT_VERSIONS for content in contents.values())
    if contents and not dry_run:
        row.feedback_instance_content = None
    return len(contents), feedback_count
