"""The format of a new .html file the Assistant creates in a session (architecture/output-html-v1.md
§ Identity, H30)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.content.output_slots import output_deliverable_path_profiles, output_deliverable_profiles
from app.repositories.session_reads import get_current_instrument_snapshot
from app.services.instrument_snapshot import deck_deliverable_keys

RESOURCES = Path(__file__).resolve().parents[1] / "resources"


def _snapshot(session_id: str) -> dict[str, Any]:
    return get_current_instrument_snapshot(session_id) or {}


def staged_html_mode(session_id: str, path: str) -> str | None:
    """output_html_v1 for a shell file promoted to a new .html path in a session with output slots (H30)."""
    return "output_html_v1" if path.endswith(".html") and output_deliverable_profiles(_snapshot(session_id)) else None


def new_html_file(session_id: str, path: str, content: Any) -> tuple[str | None, Any]:
    """The content mode and body of a new file the Assistant writes at `path`.

    In a session with output slots every new .html file is output_html_v1 (H30): empty content
    seeds the template of the slot whose path matches, else the document template.
    Otherwise a new .html file is a deck in a deck session and text in any other session."""
    if not path.endswith(".html"):
        return None, content
    snapshot = _snapshot(session_id)
    if output_deliverable_profiles(snapshot):
        profile = output_deliverable_path_profiles(snapshot).get(path, "document")
        mode, template = "output_html_v1", RESOURCES / "output_templates" / f"{profile}.html"
    elif deck_deliverable_keys(snapshot):
        mode, template = "deck_html_v1", RESOURCES / "deck_template.html"
    else:
        return None, content
    return mode, template.read_text(encoding="utf-8") if content == "" else content
