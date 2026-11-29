from __future__ import annotations

from typing import Any


def _assistant_reply_integrity(
    *,
    messages: list[dict[str, Any]],
    events: list[dict[str, Any]],
    first_request_body: str,
    follow_up_request_body: str,
) -> bool:
    def candidate_request(body: str) -> dict[str, Any] | None:
        matches = [
            message
            for message in messages
            if message.get("role") == "candidate" and message.get("body") == body
        ]
        return matches[0] if len(matches) == 1 else None

    def linked_reply(request: dict[str, Any]) -> dict[str, Any] | None:
        request_message_id = str(request.get("message_id") or "")
        replies = [
            message
            for message in messages
            if message.get("role") == "assistant"
            and isinstance(message.get("metadata"), dict)
            and message["metadata"].get("request_message_id")
            == request_message_id
        ]
        terminals = [
            event
            for event in events
            if event.get("event_type") == "assistant_turn_completed"
            and isinstance(event.get("payload"), dict)
            and event["payload"].get("request_message_id")
            == request_message_id
            and event["payload"].get("outcome_kind") == "assistant_message"
        ]
        if len(replies) != 1 or len(terminals) != 1:
            return None
        reply = replies[0]
        if terminals[0]["payload"].get("assistant_message_id") != reply.get(
            "message_id"
        ):
            return None
        return reply

    first_request = candidate_request(first_request_body)
    follow_up_request = candidate_request(follow_up_request_body)
    if first_request is None or follow_up_request is None:
        return False
    first_reply = linked_reply(first_request)
    follow_up_reply = linked_reply(follow_up_request)
    if first_reply is None or follow_up_reply is None:
        return False
    first_body = " ".join(str(first_reply.get("body") or "").split()).casefold()
    follow_up_body = " ".join(
        str(follow_up_reply.get("body") or "").split()
    ).casefold()
    return bool(
        first_reply.get("message_id") != follow_up_reply.get("message_id")
        and first_body
        and follow_up_body
        and first_body != follow_up_body
        and "kickoff" in first_body
        and "saved change" in follow_up_body
    )


def _assistant_retry_integrity(
    *,
    messages: list[dict[str, Any]],
    events: list[dict[str, Any]],
    conversation_items: list[dict[str, Any]],
    request_message_id: str,
    failed_turn_id: str,
    candidate_id: str,
) -> bool:
    candidate_requests = [
        message
        for message in messages
        if message.get("role") == "candidate"
        and message.get("message_id") == request_message_id
    ]
    if len(candidate_requests) != 1:
        return False
    request_body = candidate_requests[0].get("body")
    if (
        not isinstance(request_body, str)
        or sum(
            message.get("role") == "candidate"
            and message.get("body") == request_body
            for message in messages
        )
        != 1
    ):
        return False

    retry_claims = [
        event
        for event in events
        if event.get("event_type") == "assistant_turn_retry_requested"
        and isinstance(event.get("payload"), dict)
        and event["payload"].get("request_message_id") == request_message_id
        and event["payload"].get("retry_of_assistant_turn_id") == failed_turn_id
    ]
    if len(retry_claims) != 1:
        return False
    retry_payload = retry_claims[0]["payload"]
    retry_turn_id = retry_payload.get("assistant_turn_id")
    if not isinstance(retry_turn_id, str) or not retry_turn_id.strip():
        return False
    if retry_payload != {
        "actor_type": "candidate",
        "assistant_turn_id": retry_turn_id,
        "candidate_id": candidate_id,
        "request_message_id": request_message_id,
        "retry_of_assistant_turn_id": failed_turn_id,
    }:
        return False

    retry_starts = [
        event
        for event in events
        if event.get("event_type") == "assistant_turn_started"
        and isinstance(event.get("payload"), dict)
        and event["payload"].get("assistant_turn_id") == retry_turn_id
    ]
    retry_terminals = [
        event
        for event in events
        if event.get("event_type")
        in {"assistant_turn_completed", "assistant_turn_failed"}
        and isinstance(event.get("payload"), dict)
        and event["payload"].get("assistant_turn_id") == retry_turn_id
    ]
    if (
        len(retry_starts) != 1
        or retry_starts[0]["payload"]
        != {
            "actor_type": "assistant",
            "assistant_turn_id": retry_turn_id,
            "candidate_id": candidate_id,
            "request_message_id": request_message_id,
        }
        or len(retry_terminals) != 1
        or retry_terminals[0].get("event_type") != "assistant_turn_completed"
    ):
        return False

    retry_replies = [
        message
        for message in messages
        if message.get("role") == "assistant"
        and isinstance(message.get("metadata"), dict)
        and message["metadata"].get("request_message_id") == request_message_id
        and message["metadata"].get("assistant_turn_id") == retry_turn_id
    ]
    if len(retry_replies) != 1:
        return False
    terminal_payload = retry_terminals[0]["payload"]
    if (
        terminal_payload.get("request_message_id") != request_message_id
        or terminal_payload.get("outcome_kind") != "assistant_message"
        or terminal_payload.get("assistant_message_id")
        != retry_replies[0].get("message_id")
    ):
        return False

    failed_receipts = [
        item
        for item in conversation_items
        if item.get("kind") == "assistant_failure"
        and item.get("request_message_id") == request_message_id
        and item.get("assistant_turn_id") == failed_turn_id
    ]
    return len(failed_receipts) == 1 and failed_receipts[0].get("can_retry") is False
