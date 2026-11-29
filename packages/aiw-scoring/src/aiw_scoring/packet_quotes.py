"""The "Person added" packet entry of an Add to chat context item, with its quoted text (L553).

Split from packet_builder.py (file size cap). The quote repeats resolve_context_item of
apps/api/app/services/candidate_workspace_context.py on the exported rows. A source_html_v1
item stores one normalized quote and quote_verified. Any other item stores UTF-16 ranges of a
document_v1 block, a deck or output HTML element, a plain text body or an AI message, each
with the sha256 of its text; the ranges join as the app joins them.
"""

import hashlib
import re
import unicodedata
from typing import Any

from aiw_scoring.html_text import element_text
from aiw_scoring.packets import _is_entry, fenced
from aiw_scoring.protected_content import protected_source_titles, source_title

SOURCE_QUOTE_KEYS = frozenset({"quote", "quote_sha256", "quote_verified"})
# candidate_workspace_context.MAX_CONTEXT_SEGMENTS and MAX_QUOTE_CHARS.
MAX_CONTEXT_SEGMENTS = 20
MAX_QUOTE_CHARS = 4_000
# candidate_workspace_context.UNVERIFIED_QUOTE_LINE: the Assistant read it after such a quote.
UNVERIFIED_QUOTE_LINE = "This text was not found in the source's static text."
SEPARATOR = "\n…\n"


def is_entry(event, packet):
    if event["event_type"] == "workspace_source_attached":
        return _protected_attachment(event, packet.trace.artifacts, packet.protected)
    return _is_entry(event)


def _protected_attachment(event, artifacts, facts):
    artifact = artifacts.get((event["payload"] or {}).get("artifact_id")) or {}
    return (event["actor"] == "candidate" and artifact.get("status") == "source"
            and source_title(artifact.get("title", "")) in protected_source_titles(facts))


def unshared_quote_acts(records, packet, facts):
    """Join packet add acts to their ordered source events; leave the rendered trace intact."""
    events = sorted(records.events, key=lambda event: event["stream_position"])
    end = next((i for i, event in enumerate(events)
                if event["event_type"] == "session_submitted"), len(events))
    events = events[:end]
    candidates = {row["message_id"] for row in records.workspace_messages
                  if row["role"] == "candidate"}
    requests = {event["payload"]["message_id"] for event in events
                if event["event_type"] == "workspace_message_appended"
                and event["payload"].get("message_id") in candidates}
    items = {row["context_item_id"]: row for row in records.workspace_context_items}
    artifacts = {row["artifact_id"]: row for row in records.artifacts}
    added = [event for event in events if event["event_type"] == "context_added_to_chat"
             or (event["event_type"] == "workspace_source_attached"
                 and _protected_attachment(event, artifacts, facts))]
    acts = [act for act in packet["trace"] if act["kind"] == "added_to_chat"]
    unshared = set()
    for act, event in zip(acts, added, strict=True):
        if event["event_type"] != "context_added_to_chat":
            continue
        item = items.get((event["payload"] or {}).get("context_item_id")) or {}
        if (item.get("removed_at") is not None
                or item.get("consumed_by_request_message_id") not in requests):
            unshared.add(act["id"])
    return unshared


def attachment_entry(packet, payload, at):
    title = packet.title(payload.get("artifact_id"))
    return [f"**{packet.next_id('F')}** · {at} · Person added {title} to the chat"]


def context_entry(packet: Any, payload: dict[str, Any], at: str) -> list[str]:
    """The entry of a context_added_to_chat event: its header line, then its quoted text."""
    revision = packet.trace.revisions.get(payload.get("source_revision_id") or "") or {}
    artifact_id = revision.get("artifact_id")
    shown = packet.shown(payload.get("source_revision_id"), artifact_id)
    text = f"Person added {packet.title(artifact_id)} to the chat{shown}"
    return [f"**{packet.next_id('F')}** · {at} · {text}" + _context_quote(packet, payload)]


def _context_quote(packet: Any, payload: dict[str, Any]) -> str:
    """The fenced quote of the event's context item, or a MISSING line, after a blank line.

    An unverified source quote is followed by UNVERIFIED_QUOTE_LINE. The platform checked each
    segment when it created the item; a stored segment that fails the same check raises
    ValueError with a fixed code (context_item_segments_invalid, context_item_source_quote_invalid,
    context_item_range_invalid or context_item_quote_mismatch).
    """
    item_id = payload.get("context_item_id")
    item = packet.trace.context_items.get(item_id or "")
    if item is None:
        return "\n\n" + packet.missing(f"context item {item_id} is not in workspace_context_items")
    segments = item.get("segments")
    if (
        not isinstance(segments, list)
        or not 1 <= len(segments) <= MAX_CONTEXT_SEGMENTS
        or not all(isinstance(segment, dict) for segment in segments)
    ):
        raise ValueError("context_item_segments_invalid")
    if any("quote" in segment for segment in segments):
        return "\n\n" + _source_quote(packet, item_id, segments)
    if item["source_kind"] == "assistant_message":
        message = packet.trace.messages.get(item["source_id"]) or {}
        if message.get("body") is None:
            return "\n\n" + packet.missing(f"message {item['source_id']} body")
        texts: Any = {"message-body": message["body"]}
    else:
        revision_id = item["source_revision_id"]
        revision = packet.trace.revisions.get(revision_id)
        if revision is None:
            return "\n\n" + packet.missing(f"revision {revision_id} is not in artifact_revisions")
        if revision["content"] is None:
            return "\n\n" + packet.missing(f"revision {revision_id} content was purged")
        texts = _NodeTexts(revision)
    quotes = [_quote(texts, segment) for segment in segments]
    return "\n\n" + fenced(SEPARATOR.join(quotes))


class _NodeTexts:
    """The text a range indexes in a revision: an HTML element, a document block or the body."""

    def __init__(self, revision: dict[str, Any]) -> None:
        self.content = revision["content"]
        self.mode = (revision.get("metadata") or {}).get("content_mode")

    def get(self, node: str) -> str | None:
        content = self.content
        if self.mode in ("deck_html_v1", "output_html_v1") and isinstance(content, str):
            return element_text(content, node)
        if isinstance(content, dict) and content.get("schema_version") == "document_v1":
            return next((b["text"] for b in content["blocks"] if b["block_id"] == node), None)
        return content if isinstance(content, str) and node == "content" else None


def _source_quote(packet: Any, item_id: object, segments: list[dict[str, Any]]) -> str:
    """The stored source quote as candidate_workspace_context._source_quote checks it: one
    segment, a normalized quote of at most MAX_QUOTE_CHARS characters, its sha256 and a bool
    quote_verified. Retention sets quote to None and keeps the other keys."""
    segment = segments[0]
    if (
        len(segments) != 1
        or set(segment) != SOURCE_QUOTE_KEYS
        or not isinstance(segment["quote_verified"], bool)
        or not isinstance(segment["quote_sha256"], str)
    ):
        raise ValueError("context_item_source_quote_invalid")
    quote = segment["quote"]
    if quote is None:
        return packet.missing(f"context item {item_id} quote was purged")
    if (
        not isinstance(quote, str)
        or not quote
        or len(quote) > MAX_QUOTE_CHARS
        or quote != _normalize(quote)
        or hashlib.sha256(quote.encode("utf-8")).hexdigest() != segment["quote_sha256"]
    ):
        raise ValueError("context_item_source_quote_invalid")
    note = "" if segment["quote_verified"] else "\n\n" + UNVERIFIED_QUOTE_LINE
    return fenced(quote) + note


def _normalize(text: str) -> str:
    """app/core/source_html.py normalize_quote: NFC, whitespace runs to one space, trim."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()


def _quote(texts: Any, segment: dict[str, Any]) -> str:
    """The UTF-16 slice of a range, checked as candidate_workspace_context._utf16_slice and
    resolve_context_item check it: a known node, a non-blank slice and its sha256."""
    node, start, end = (segment.get(key) for key in ("text_node_id", "start_utf16", "end_utf16"))
    text = texts.get(node) if isinstance(node, str) else None
    encoded = (text or "").encode("utf-16-le")
    if text is None or type(start) is not int or type(end) is not int:
        raise ValueError("context_item_range_invalid")
    if not 0 <= start < end <= len(encoded) // 2:
        raise ValueError("context_item_range_invalid")
    try:
        quote = encoded[start * 2 : end * 2].decode("utf-16-le")
    except UnicodeDecodeError:
        raise ValueError("context_item_range_invalid") from None
    if not quote.strip():
        raise ValueError("context_item_range_invalid")
    if hashlib.sha256(quote.encode("utf-8")).hexdigest() != segment.get("quote_sha256"):
        raise ValueError("context_item_quote_mismatch")
    return quote
