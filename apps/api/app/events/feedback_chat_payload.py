"""Validate feedback chat event references and delivery metadata.

The validator accepts steps_v1 card IDs such as dil_6 and dotted IDs such as
diligence.reads_final_version for stored events (L539).
"""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from app.events.envelope import EventValidationError

MOVE_ID = re.compile(r"(?:delegation|description|discernment|diligence)\.[a-z_]+|(?:del|des|dil|dis)_[0-9]+")


def validate_feedback_chat_payload(event_type: str, payload: dict[str, Any]) -> None:
    allowed = {"message_id", "move_id", "plan_item_id", "review_kind"} if event_type == "feedback_chat_label_flagged" else {
        "message_id", "status", "llm_call_id", "content_ref", "failure_code",
    }
    if event_type == "feedback_chat_reply_delivered":
        allowed.update(("move_ids", "example_omitted"))
    if event_type in {"feedback_chat_reply_delivered", "feedback_chat_reply_failed"}:
        allowed.update(("queue_wait_ms", "model_ms"))
    if set(payload) - allowed:
        raise EventValidationError("feedback chat payload must contain references only")
    if any(key in payload and (type(payload[key]) is not int or payload[key] < 0)
           for key in ("queue_wait_ms", "model_ms")) or (
            "example_omitted" in payload and type(payload["example_omitted"]) is not bool):
        raise EventValidationError("feedback chat payload must contain references only")
    if event_type == "feedback_chat_label_flagged" and (
            set(payload) != allowed or payload.get("review_kind") not in {"move_label", "source_fact"}
            or ((payload.get("move_id") is None) == (payload.get("plan_item_id") is None))
            or (payload.get("review_kind") == "move_label" and payload.get("move_id") is None)
            or (payload.get("plan_item_id") is not None and (not isinstance(payload["plan_item_id"], str)
                or not re.fullmatch(r"[a-z][a-z0-9_]*", payload["plan_item_id"])))):
        raise EventValidationError("feedback flag requires message and move references")
    move_ids = [payload["move_id"]] if payload.get("move_id") is not None else payload.get("move_ids", [])
    if (not isinstance(move_ids, list) or any(not isinstance(value, str) for value in move_ids)
            or len(move_ids) != len(set(move_ids)) or any(
                not MOVE_ID.fullmatch(value) for value in move_ids)):
        raise EventValidationError("invalid feedback move references")
    if "failure_code" in payload and (event_type != "feedback_chat_reply_failed" or payload["failure_code"] not in {"timeout", "provider_error", "invalid_output", "invalid_reference", "job_failed", "flag_persistence", "filtered", "closed", "feedback_chat_bundle_unavailable"}):
        raise EventValidationError("invalid feedback chat failure code")
    if "content_ref" in payload:
        ref = payload["content_ref"]
        if not isinstance(ref, dict) or set(ref) != {"store", "key", "field", "content_length"}:
            raise EventValidationError("invalid feedback chat content reference")
        if ref["store"] != "feedback_chat_messages" or ref["field"] != "text":
            raise EventValidationError("invalid feedback chat content store")
        try:
            UUID(str(ref["key"]))
            if payload.get("message_id") != ref["key"] or type(ref["content_length"]) is not int or ref["content_length"] < 0:
                raise ValueError
        except (ValueError, TypeError):
            raise EventValidationError("invalid feedback chat content key") from None
    for key in ("message_id", "llm_call_id"):
        if payload.get(key) is not None:
            try:
                UUID(str(payload[key]))
            except (ValueError, TypeError):
                raise EventValidationError("invalid feedback chat identifier") from None
    if "status" in payload and payload["status"] not in {"pending", "delivered", "failed"}:
        raise EventValidationError("invalid feedback chat status")
