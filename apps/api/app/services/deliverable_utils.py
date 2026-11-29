from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from app.repositories.store import store


def list_session_deliverables(session_id: UUID) -> list[dict]:
    items = store.session_deliverables.values_where(session_id=str(session_id))
    return sorted(items, key=_deliverable_sort_key, reverse=True)


def get_deliverable(deliverable_id: UUID) -> dict | None:
    return store.session_deliverables.get(deliverable_id)


def render_deliverable_submission_text(row: dict | None) -> str:
    if row is None:
        return ""
    markdown = str(row.get("content_markdown", "") or "")
    content_json = row.get("content_json")
    if isinstance(content_json, dict):
        return render_slide_content_markdown(content_json, markdown)
    return markdown


def render_slide_content_markdown(content_json: dict[str, Any] | None, fallback_markdown: str) -> str:
    if not isinstance(content_json, dict):
        return fallback_markdown

    slides = content_json.get("slides")
    if not isinstance(slides, list) or len(slides) == 0:
        return fallback_markdown

    blocks: list[str] = []
    for index, item in enumerate(slides, start=1):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title", "")).strip() or f"Slide {index}"
        bullets = item.get("bullets")
        speaker_notes = str(item.get("speakerNotes", "")).strip()
        blocks.append(f"## Slide {index}: {title}")
        if isinstance(bullets, list):
            for bullet in bullets:
                bullet_text = str(bullet).strip()
                if bullet_text:
                    blocks.append(f"- {bullet_text}")
        if speaker_notes:
            blocks.append(f"Speaker notes: {speaker_notes}")
    transcript = "\n".join(blocks).strip()
    return transcript or fallback_markdown


def _deliverable_sort_key(row: dict) -> tuple[datetime, str]:
    timestamp = row.get("updated_at") or row.get("created_at") or ""
    try:
        parsed = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
    except ValueError:
        parsed = datetime.min
    return parsed, str(row.get("id", ""))
