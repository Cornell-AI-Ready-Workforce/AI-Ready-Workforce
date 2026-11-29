"""Serialize provider responses for retained raw call records."""

import json
from typing import Any


def _raw_response_body_text(response: Any) -> str:
    if isinstance(response, str):
        return response
    if isinstance(response, bytes):
        return response.decode("utf-8", errors="replace")
    if hasattr(response, "model_dump_json"):
        return str(response.model_dump_json())
    if hasattr(response, "model_dump"):
        return json.dumps(response.model_dump(), sort_keys=True, default=str)
    return json.dumps(response, sort_keys=True, default=str)
