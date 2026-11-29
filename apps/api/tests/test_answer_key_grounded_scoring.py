from __future__ import annotations

import hashlib
import json


from app.services.scoring import (
    _event_trace_for_prompt,
)


def test_event_trace_omits_transport_ids_and_hashes_stripped_source() -> None:
    event = {
        "event_type": "sql_query_run",
        "payload": {
            "provider_tool_call_id": "provider-call-1",
            "assistant_tool_invocation_id": "invocation-1",
            "assistant_turn_id": "turn-1",
            "request_message_id": "request-1",
            "assistant_message_id": "assistant-1",
            "message_id": "message-1",
            "result_sha256": "a" * 64,
            "result_bytes": 2048,
            "content_hash": "b" * 64,
            "tool_name": "sql_query",
            "query_length": 42,
            "path": "queries/report.sql",
        },
    }
    expected_source = {
        "event_type": "sql_query_run",
        "payload": {
            "tool_name": "sql_query",
            "query_length": 42,
            "path": "queries/report.sql",
        },
    }
    expected_hash = hashlib.sha256(
        json.dumps(
            expected_source,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()

    assert _event_trace_for_prompt([event]) == [
        {
            "pointer_id": "event:1",
            "source_hash": expected_hash,
            **expected_source,
        }
    ]
