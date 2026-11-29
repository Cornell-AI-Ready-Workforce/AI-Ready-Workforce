"""One file of an A/B packet's frozen workspace, with the text that the frozen grep and shell see."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from app.content.formats import resolve_format
from app.services.candidate_workspace_read_tool import reads_as_projection


@dataclass(frozen=True)
class FrozenFile:
    artifact_id: str
    path: str
    revision_id: str
    content_hash: str
    content: str
    read_content: Any = None
    # The revision's metadata and stored format: the frozen read of a source resolves its format from them.
    metadata: dict[str, Any] = field(default_factory=dict)
    format: str | None = None


def frozen_text(value: Any, metadata: dict[str, Any]) -> str:
    """Grep and shell text. A source is its format's grep text (the text projection), as in production.

    Other formats keep the stored text that the frozen runner has always searched."""
    if reads_as_projection({"metadata": metadata}):
        return resolve_format(None, {"content": value, "metadata": metadata}).grep_text(value)
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def projection_fields(item: FrozenFile) -> dict[str, Any]:
    """The revision fields that make `_read_page` return a source's projection, as in production.

    None for other formats: the fields would count against the read budget and select a format, so
    a paged read would return fewer bytes and an unknown content_mode would fail. Their frozen reads
    stay byte-identical."""
    if reads_as_projection({"metadata": item.metadata}):
        return {"metadata": item.metadata, "format": item.format}
    return {}
