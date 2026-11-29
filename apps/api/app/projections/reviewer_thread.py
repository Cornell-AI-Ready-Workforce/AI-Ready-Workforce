from __future__ import annotations

from app.projections.stream import StreamSlice, StreamSliceError, validate_stream_slice


_CANDIDATE_VISIBLE_ROLES = {"candidate", "assistant"}


def reviewer_thread(stream: StreamSlice) -> list[dict]:
    validate_stream_slice(stream)
    projected: list[dict] = []
    for message in sorted(stream.messages, key=lambda item: int(item.get("seq") or 0)):
        role = message.get("role")
        if role not in _CANDIDATE_VISIBLE_ROLES:
            raise StreamSliceError("invalid_message_role")
        if message.get("seq") is None or message.get("body") is None or message.get("created_at") is None:
            raise StreamSliceError("malformed_workspace_message")
        projected.append(
            {
                "seq": int(message["seq"]),
                "role": role,
                "body": str(message["body"]),
                "created_at": message["created_at"],
            }
        )
    return projected
