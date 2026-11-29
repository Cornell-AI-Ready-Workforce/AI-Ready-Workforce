"""Assistant packets bind Add-to-chat context on an output_html_v1 file to a data-id element's flattened text.

test_agent_bundle_ab_source_quotes.py covers source_html_v1 quotes."""

from __future__ import annotations

import hashlib

import pytest

from app.core.source_html import quote_sha256
from app.services.agent_bundle_ab_context import _validated_bound_context
from app.services.agent_bundle_ab_errors import ExportValidationError
from html_format_helpers import filled

OUTPUT = filled("document", {"title": "Plan", "p1": "😀 Revenue grew <strong>4%</strong>."})


def _bound(content: str, mode: str, segments: list[dict]) -> list[dict]:
    revision = {"revision_id": "rev-1", "content": content, "content_hash": "hash", "content_purged_at": None,
                "metadata": {"content_mode": mode, "path": "file.html"}}
    item = {"session_id": "s1", "context_item_id": "ctx-1", "source_kind": "artifact_revision", "source_id": "a1",
            "source_revision_id": "rev-1", "source_content_hash": "hash", "segments": segments,
            "consumed_by_request_message_id": "m1"}
    return _validated_bound_context({"message_id": "m1", "metadata": {"context_item_ids": ["ctx-1"]}}, session_id="s1",
                                   all_context=[item], revisions_by_id={"rev-1": revision}, messages_by_id={})


def _selection(start: int, end: int, quote: str, node: str = "p1") -> dict:
    return {"text_node_id": node, "start_utf16": start, "end_utf16": end,
            "quote_sha256": hashlib.sha256(quote.encode()).hexdigest()}


def test_output_selection_resolves_by_data_id_and_utf16_offsets_in_flattened_text():
    # "😀" is two UTF-16 units, so "grew 4%" starts at unit 11 of "😀 Revenue grew 4%.".
    [context] = _bound(OUTPUT, "output_html_v1", [_selection(11, 18, "grew 4%"), _selection(0, 4, "Plan", "title")])
    assert context["resolved_quote"] == "grew 4%\n…\nPlan"


@pytest.mark.parametrize(("segment", "code"), [
    (_selection(11, 18, "grew 4%", node="missing"), "context_range_invalid"),
    (_selection(0, 7, "<!DOCTY", node="content"), "context_range_invalid"),
    ({"quote": "grew 4%", "quote_sha256": quote_sha256("grew 4%"), "quote_verified": True}, "context_range_invalid"),
    (_selection(11, 18, "grew 5%"), "context_quote_hash_mismatch"),
], ids=["unknown-id", "whole-body-offsets", "quote-segment", "other-text"])
def test_output_selection_outside_its_element_text_is_refused(segment, code):
    with pytest.raises(ExportValidationError, match=f"^{code}$"):
        _bound(OUTPUT, "output_html_v1", [segment])
