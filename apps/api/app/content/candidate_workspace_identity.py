from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_tool_result(result: Any) -> str:
    return json.dumps(
        result,
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )


def tool_result_sha256(result: Any) -> str:
    return hashlib.sha256(canonical_tool_result(result).encode("utf-8")).hexdigest()


def workspace_content_hash(content: Any) -> str:
    encoded = json.dumps(
        content,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def workspace_artifact_path(
    metadata: dict[str, Any] | None,
    title: object,
) -> str:
    path = metadata.get("path") if metadata is not None else None
    return str(path or title or "").strip().replace("\\", "/")
