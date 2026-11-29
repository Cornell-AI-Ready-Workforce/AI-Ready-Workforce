"""Bind the context items a request consumed (Add to chat) to their frozen sources in an A/B export.

Text bodies bind UTF-16 offsets into the whole string (`content`) and `document_v1` bodies into a block.
`output_html_v1` binds a `data-id` text element and UTF-16 offsets into its flattened text
(output-html-v1.md). `source_html_v1` binds one normalized quote and its `quote_sha256`.
"""

from __future__ import annotations

import hashlib
from typing import Any

from app.content.formats import FormatError, resolve_format
from app.content.output_html_rules import TEXT_TAGS, OutputHTMLValidationError
from app.core.deck_html import flatten_text
from app.core.output_html import parse_output
from app.core.source_html import normalize_quote, quote_sha256
from app.schemas.documents import is_document_v1
from app.services.agent_bundle_ab_errors import ExportValidationError


def _text_sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _utf16_slice(value: str, start: Any, end: Any) -> str:
    if (
        isinstance(start, bool)
        or isinstance(end, bool)
        or not isinstance(start, int)
        or not isinstance(end, int)
        or start < 0
        or end <= start
    ):
        raise ExportValidationError("context_range_invalid")
    encoded = value.encode("utf-16-le")
    if end * 2 > len(encoded):
        raise ExportValidationError("context_range_invalid")
    try:
        return encoded[start * 2 : end * 2].decode("utf-16-le")
    except UnicodeDecodeError as exc:
        raise ExportValidationError("context_range_invalid") from exc


def _context_source_text(
    item: dict[str, Any],
    *,
    revisions_by_id: dict[str, dict[str, Any]],
    messages_by_id: dict[str, dict[str, Any]],
) -> tuple[Any, str]:
    source_kind = item.get("source_kind")
    if source_kind == "artifact_revision":
        revision = revisions_by_id.get(str(item.get("source_revision_id") or ""))
        if revision is None or revision.get("content_purged_at") is not None:
            raise ExportValidationError("context_source_missing_or_purged")
        if revision.get("content_hash") != item.get("source_content_hash"):
            raise ExportValidationError("context_source_hash_mismatch")
        return revision.get("content"), "artifact_revision"
    if source_kind == "assistant_message":
        message = messages_by_id.get(str(item.get("source_id") or ""))
        if message is None or message.get("role") != "assistant":
            raise ExportValidationError("context_source_missing_or_purged")
        content = str(message.get("body") or "")
        if _text_sha256(content) != item.get("source_content_hash"):
            raise ExportValidationError("context_source_hash_mismatch")
        return content, "assistant_message"
    raise ExportValidationError("context_source_invalid")


def _output_tree(content: Any, revision: dict[str, Any]) -> Any:
    """The parsed body of an output_html_v1 revision, or None for another format."""
    if resolve_format(None, revision).format_id != "output_html_v1":
        return None
    try:
        # Stored bodies passed the size guard when written.
        return parse_output(content, size_guard=False)
    except OutputHTMLValidationError as exc:
        raise ExportValidationError("context_source_invalid") from exc


def _range_quote(segment: Any, content: Any, source_kind: str, tree: Any = None) -> str:
    """Resolve one UTF-16 range segment against its source text and check the quote hash.

    An output_html_v1 segment indexes into the flattened text of its data-id text element.
    """
    if not isinstance(segment, dict):
        raise ExportValidationError("context_range_invalid")
    node_id = segment.get("text_node_id")
    if source_kind == "assistant_message":
        if node_id != "message-body" or not isinstance(content, str):
            raise ExportValidationError("context_range_invalid")
        source_text = content
    elif tree is not None:
        element = next((node for node in tree.iter() if node.get("data-id") == node_id), None)
        if element is None or element.tag not in TEXT_TAGS:
            raise ExportValidationError("context_range_invalid")
        source_text = flatten_text(element)
    elif isinstance(content, str) and node_id == "content":
        source_text = content
    elif is_document_v1(content):
        blocks = content.get("blocks")
        block = (
            next(
                (
                    candidate
                    for candidate in blocks
                    if isinstance(candidate, dict) and candidate.get("block_id") == node_id
                ),
                None,
            )
            if isinstance(blocks, list)
            else None
        )
        if block is None or not isinstance(block.get("text"), str):
            raise ExportValidationError("context_range_invalid")
        source_text = block["text"]
    else:
        raise ExportValidationError("context_range_invalid")
    quote = _utf16_slice(
        source_text,
        segment.get("start_utf16"),
        segment.get("end_utf16"),
    )
    if not quote.strip() or _text_sha256(quote) != segment.get("quote_sha256"):
        raise ExportValidationError("context_quote_hash_mismatch")
    return quote


def _source_quote(segments: list[Any], revision: dict[str, Any]) -> dict[str, Any] | None:
    """The quote segment of a source_html_v1 item, or None for another format.

    The quote must be stored normalized and match its hash. The returned segment
    leaves out the reviewer-only quote_verified, so the Assistant packet never carries it.
    """
    try:
        format_id = resolve_format(None, revision).format_id
    except FormatError as exc:
        raise ExportValidationError("context_source_invalid") from exc
    if format_id != "source_html_v1":
        return None
    segment = segments[0]
    if (
        len(segments) != 1
        or not isinstance(segment, dict)
        or set(segment) - {"quote_verified"} != {"quote", "quote_sha256"}
        or not isinstance(segment.get("quote_verified", False), bool)
    ):
        raise ExportValidationError("context_range_invalid")
    quote = segment["quote"]
    if (
        not isinstance(quote, str)
        or not quote
        or len(quote) > 4_000
        or normalize_quote(quote) != quote
        or quote_sha256(quote) != segment["quote_sha256"]
    ):
        raise ExportValidationError("context_quote_hash_mismatch")
    return {"quote": quote, "quote_sha256": segment["quote_sha256"]}


def _validated_bound_context(
    request: dict[str, Any],
    *,
    session_id: str,
    all_context: list[dict[str, Any]],
    revisions_by_id: dict[str, dict[str, Any]],
    messages_by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    rows = [
        row
        for row in all_context
        if row.get("session_id") == session_id
        and row.get("consumed_by_request_message_id") == request.get("message_id")
    ]
    metadata = request.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    context_ids = metadata.get("context_item_ids")
    if context_ids is None and not rows:
        return []
    if (
        not isinstance(context_ids, list)
        or not 1 <= len(context_ids) <= 8
        or any(not isinstance(item, str) for item in context_ids)
    ):
        raise ExportValidationError("context_binding_invalid")
    rows_by_id = {str(row.get("context_item_id")): row for row in rows}
    if set(rows_by_id) != set(context_ids) or len(rows_by_id) != len(context_ids):
        raise ExportValidationError("context_binding_invalid")
    result: list[dict[str, Any]] = []
    total_chars = 0
    for context_id in context_ids:
        row = rows_by_id[context_id]
        content, source_kind = _context_source_text(
            row,
            revisions_by_id=revisions_by_id,
            messages_by_id=messages_by_id,
        )
        segments = row.get("segments")
        if not isinstance(segments, list) or not 1 <= len(segments) <= 20:
            raise ExportValidationError("context_range_invalid")
        revision = revisions_by_id[str(row.get("source_revision_id") or "")] if (
            source_kind == "artifact_revision") else None
        source_quote = _source_quote(segments, revision) if revision is not None else None
        tree = _output_tree(content, revision) if revision is not None and source_quote is None else None
        quotes = ([source_quote["quote"]] if source_quote is not None
                  else [_range_quote(segment, content, source_kind, tree) for segment in segments])
        resolved = "\n…\n".join(quotes)
        total_chars += len(resolved)
        if total_chars > 4_000:
            raise ExportValidationError("context_too_large")
        result.append(
            {
                key: row.get(key)
                for key in (
                    "context_item_id",
                    "source_kind",
                    "source_id",
                    "source_revision_id",
                    "source_content_hash",
                    "segments",
                )
            }
            | {"resolved_quote": resolved}
            | ({"segments": [source_quote]} if source_quote is not None else {})
        )
    return result
