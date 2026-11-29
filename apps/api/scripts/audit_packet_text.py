"""Text helpers of the audit packet: timestamps, JSON lines and revision text."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from app.content.document_operations import document_v1_to_markdown
from app.content.formats import format_spec
from app.schemas.documents import is_document_v1


def utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def iso(value: str) -> str:
    return utc(value).isoformat().replace("+00:00", "Z")


def jsonl(rows: list[Any]) -> str:
    return "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows)


def text_of(content: Any) -> str:
    return content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, indent=2, sort_keys=True)


def revision_text(revision: dict) -> str | None:
    content, mode = revision.get("content"), (revision.get("metadata") or {}).get("content_mode")
    if revision.get("content_purged_at") or content is None:
        return None
    # HTML formats contribute the Markdown their submission renders.
    if mode in ("deck_html_v1", "output_html_v1", "source_html_v1"):
        return format_spec(mode).submission_markdown(content)
    return document_v1_to_markdown(content) if is_document_v1(content) else text_of(content)
