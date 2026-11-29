"""Synthetic output-HTML save bodies for local QA and scale checks."""

from __future__ import annotations

from typing import Any

def build_output_revision_payload(artifact: dict[str, Any], *, client_save_id: str) -> dict[str, Any]:
    """An output_transaction_v1 save that replaces the first body paragraph."""
    from app.core.deck_html import flatten_text
    from app.core.output_html import parse_output
    from scripts.seed_qa_session import SYNTHETIC_QA_BODY

    latest = artifact.get("latest_revision")
    if not isinstance(latest, dict) or not isinstance(latest.get("content"), str):
        raise RuntimeError("candidate deliverable is not an editable output_html_v1")
    paragraph = next((node for node in parse_output(latest["content"]).iter("p")
                      if node.get("data-id") and node.get("data-field") is None), None)
    if paragraph is None:
        raise RuntimeError("candidate deliverable has no output_html_v1 body paragraph")
    return {
        "schema_version": "output_transaction_v1",
        "base_revision_id": str(latest["revision_id"]),
        "client_save_id": client_save_id,
        "ops": [{"kind": "set_text", "id": paragraph.get("data-id"), "expected_text": flatten_text(paragraph),
                 "html": SYNTHETIC_QA_BODY}],
    }
