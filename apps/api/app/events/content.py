"""Content-by-reference helpers (WS10 A2).

Events locate a raw body in a separately purgeable store without embedding that
body in the append-only stream.
"""

from __future__ import annotations

from typing import Any


def content_reference(*, store: str, key: str, field: str, body: str | None) -> dict[str, Any]:
    """Build a content-by-reference payload — never embeds the raw body."""
    return {
        "store": store,
        "key": str(key),
        "field": field,
        "content_length": len(body or ""),
    }
