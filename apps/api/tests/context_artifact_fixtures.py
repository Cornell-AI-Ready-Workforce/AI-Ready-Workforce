"""Document and deck selection fixtures for workspace context readers."""

from pathlib import Path
import hashlib

from app.services.candidate_workspace import workspace_service
from app.core.deck_html import canonicalize_deck
from uuid import uuid4


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()



def _document() -> dict:
    return {
        "schema_version": "document_v1",
        "presentation_type": "document",
        "presentation": {},
        "blocks": [
            {
                "block_id": "heading",
                "block_type": "heading",
                "text": "Recovery plan",
                "attributes": {"level": 1},
                "marks": [],
            },
            {
                "block_id": "body",
                "block_type": "paragraph",
                "text": "Choose Thursday 😀 and verify the room.",
                "attributes": {},
                "marks": [],
            },
        ],
    }



def _deck_selection(artifact: dict, *, quote: str = "Net change: +21", start: int = 0) -> dict:
    revision = artifact["latest_revision"]
    return {
        "context_item_id": str(uuid4()),
        "source_kind": "artifact_revision",
        "source_id": artifact["artifact_id"],
        "source_revision_id": revision["revision_id"],
        "source_content_hash": revision["content_hash"],
        "segments": [{
            "text_node_id": "s3-b1",
            "start_utf16": start,
            "end_utf16": start + len(quote.encode("utf-16-le")) // 2,
            "quote_sha256": _sha(quote),
        }],
    }



DECK_SMOKE = (
    Path(__file__).resolve().parents[3]
    / "examples/assessments/mint-manifests/deck-smoke/materials/attempt_1/templates/workforce_plan.html"
)


def _deck_artifact(session_id: str, *, content: str | None = None) -> dict:
    return workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="html",
        title="workforce_plan.html",
        content=canonicalize_deck(content if content is not None else DECK_SMOKE.read_text()).decode(),
        created_by_actor="system",
        metadata={"path": "outputs/workforce_plan.html", "content_mode": "deck_html_v1"},
    )

