"""aiw_scoring.packet_quotes checks an Add to chat item as candidate_workspace_context does (L553, plan item 8).

The steps_v1 packet repeats the platform's segment count, stored-quote and range checks on the exported rows,
so the judge reads the quote the Assistant read. Both sides must accept and refuse the same rows. The two
documented differences are asserted as differences.
"""

import hashlib
from itertools import combinations
from unittest.mock import patch

import pytest
from aiw_scoring import html_text, packet_quotes
from aiw_scoring.packet_builder import _Packet
from aiw_scoring.packets import Trace, fenced

from app.core import source_html
from app.core.workspace_errors import WorkspaceConflictError
from app.repositories.store import store
from app.services import candidate_workspace_context as platform
from app.services.candidate_workspace_formats import workspace_format_id
from test_aiw_scoring_html_text import ELEMENT_BODIES, SOURCES

IDS = dict(tenant_id="tenant_a", session_id="s1")
# Surrogate pairs, combining marks, and the whitespace that \s matches.
EDGE_TEXTS = (
    "Badge at 09:00 \U0001f3ab sharp", "\U0001f3ab\U0001f3ab", "a\U0001f3ab", "é café",
    "Lunch\nat noon", "  padded\t\r\n text  ", "a b c　d\x1ce", "​", " ", "x",
)


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def element_texts():
    """The texts a context range indexes in the html_text corpus, plus the edge texts."""
    texts = set(EDGE_TEXTS)
    for body, parse in ELEMENT_BODIES.values():
        ids = {node.get("data-id") for node in parse(body).iter() if node.get("data-id")}
        texts.update(html_text.element_text(body, key) for key in ids)
    return sorted(text for text in texts if text is not None)


TEXTS = element_texts()


def ranges(text):
    """Every range of a short text; the boundary ranges of a long one; refused bounds of both."""
    size = len(text.encode("utf-16-le")) // 2
    points = range(size + 2) if size <= 12 else sorted({0, 1, 2, size // 2, size - 2, size - 1, size, size + 1})
    return [*combinations(points, 2), (-1, 1), (1, 1), (2, 1), (0, None), (None, 1), (0.0, 1), (True, 1)]


def platform_quote(body, segments):
    """resolve_context_item of an AI message item: the joined quote, or None when the platform refuses it."""
    item = dict(IDS, source_kind="assistant_message", source_id="a1", source_revision_id=None,
                source_content_hash=sha(body), segments=segments)
    message = dict(IDS, message_id="a1", role="assistant", body=body)
    with patch.object(store, "candidate_workspace_messages", {"a1": message}):
        try:
            return platform.resolve_context_item(item)["resolved_quote"]
        except WorkspaceConflictError:
            return None


def packet_quote(body, segments, revision=None):
    """The packet's quote text of the same item, or None when the packet refuses it."""
    kind = "assistant_message" if revision is None else "artifact_revision"
    item = dict(context_item_id="q1", source_kind=kind, source_id="a1", source_revision_id="rev", segments=segments)
    trace = Trace(messages={"a1": {"message_id": "a1", "body": body}}, revisions={"rev": revision or {}},
                  context_items={"q1": item})
    try:
        return packet_quotes._context_quote(_Packet(trace, None), {"context_item_id": "q1"})
    except ValueError:
        return None


def range_segment(text, start, end):
    try:
        piece = text.encode("utf-16-le")[start * 2:end * 2].decode("utf-16-le")
    except (TypeError, UnicodeDecodeError):
        piece = ""
    return dict(text_node_id="message-body", start_utf16=start, end_utf16=end, quote_sha256=sha(piece))


def test_the_copied_constants_equal_the_platform_constants():
    assert packet_quotes.MAX_CONTEXT_SEGMENTS == platform.MAX_CONTEXT_SEGMENTS
    assert packet_quotes.MAX_QUOTE_CHARS == platform.MAX_QUOTE_CHARS
    assert packet_quotes.UNVERIFIED_QUOTE_LINE == platform.UNVERIFIED_QUOTE_LINE


def test_the_normalizers_agree_over_the_corpus_and_edge_texts():
    texts = [*TEXTS, *SOURCES.values(), *(html_text.source_text(body) for body in SOURCES.values())]
    assert len(texts) > 100
    for text in texts:
        assert packet_quotes._normalize(text) == source_html.normalize_quote(text), text[:80]


def test_the_slicers_agree_over_every_range_of_the_corpus_texts():
    assert len(TEXTS) > 100
    accepted = refused = 0
    for text in TEXTS:
        for start, end in ranges(text):
            segments = [range_segment(text, start, end)]
            expected = platform_quote(text, segments)
            assert packet_quote(text, segments) == (None if expected is None else "\n\n" + fenced(expected)), (
                text[:80], start, end)
            accepted, refused = accepted + (expected is not None), refused + (expected is None)
    assert accepted > 1000 and refused > 1000


def test_a_wrong_hash_and_joined_ranges_agree():
    text = "Badge at 09:00 \U0001f3ab sharp"
    joined = [range_segment(text, 0, 5), range_segment(text, 9, 17)]
    assert packet_quote(text, joined) == "\n\n" + fenced(platform_quote(text, joined))
    wrong = [dict(range_segment(text, 0, 5), quote_sha256=sha("Badg"))]
    assert platform_quote(text, wrong) is None and packet_quote(text, wrong) is None


SEGMENT_LISTS = {
    "empty": [], "none": None, "string": "segments", "nested_list": [["message-body"]],
    "too_many": [dict(text_node_id="message-body", start_utf16=0, end_utf16=4, quote_sha256=sha("Book"))] * 21,
    "no_node": [dict(start_utf16=0, end_utf16=4, quote_sha256=sha("Book"))],
    "no_end": [dict(text_node_id="message-body", start_utf16=0, quote_sha256=sha("Book"))],
    "no_hash": [dict(text_node_id="message-body", start_utf16=0, end_utf16=4)],
    "blank_slice": [dict(text_node_id="message-body", start_utf16=4, end_utf16=5, quote_sha256=sha(" "))],
}


@pytest.mark.parametrize("name", sorted(SEGMENT_LISTS))
def test_both_refuse_the_corrupt_range_rows(name):
    assert platform_quote("Book it.", SEGMENT_LISTS[name]) is None
    assert packet_quote("Book it.", SEGMENT_LISTS[name]) is None


def stored(quote, verified, **changes):
    return [dict(quote=quote, quote_sha256=sha(str(quote)), quote_verified=verified) | changes]


PROJECTION = {"text": "Complete privacy training first.", "data": []}
SOURCE_ROWS = {
    "hash": stored("Text.", True, quote_sha256=sha("Other text.")),
    "spaces": stored("Two  spaces.", True),
    "untrimmed": stored(" Leading space.", True),
    "long": stored("x" * 4001, True),
    "empty": stored("", True),
    "type": stored(7, True),
    "key": stored("Text.", True, extra=1),
    "purged_hash": stored(None, True, quote_sha256=None),
    "two": stored("A.", True) * 2,
}


def platform_source(segments):
    try:
        return platform._source_quote(segments, PROJECTION)
    except WorkspaceConflictError:
        return None


def packet_source(segments):
    try:
        return packet_quotes._source_quote(_Packet(Trace(), None), "q1", segments)
    except ValueError:
        return None


@pytest.mark.parametrize("name", sorted(SOURCE_ROWS))
def test_both_refuse_the_corrupt_stored_quote_rows(name):
    assert platform_source(SOURCE_ROWS[name]) is None and packet_source(SOURCE_ROWS[name]) is None


@pytest.mark.parametrize("verified", [True, False])
def test_both_accept_a_stored_quote_with_its_verification(verified):
    segments = stored("Complete privacy training first.", verified)
    assert platform_source(segments)["quote_verified"] is verified
    note = "" if verified else "\n\n" + packet_quotes.UNVERIFIED_QUOTE_LINE
    assert packet_source(segments) == fenced("Complete privacy training first.") + note


def test_difference_the_packet_refuses_a_stored_quote_without_quote_verified():
    """The platform derives a missing quote_verified once; the packet needs the stored bool."""
    for segments in (stored("Complete privacy training first.", None),
                     [{"quote": "Complete privacy training first.", "quote_sha256": sha("Complete privacy training first.")}]):
        assert platform_source(segments)["quote_verified"] is True
        assert packet_source(segments) is None


def test_difference_the_packet_reads_the_format_from_content_mode_only():
    """The platform resolves the format (resolve_format); the packet reads metadata.content_mode as stored."""
    body = next(body for name, (body, _) in ELEMENT_BODIES.items() if name.endswith("/canonical"))
    revision = dict(IDS, artifact_id="doc", content=body, metadata={"content_mode": "OUTPUT_HTML_V1"})
    with pytest.raises(WorkspaceConflictError):
        workspace_format_id({"artifact_id": "doc", "title": "outputs/Plan.html"}, revision)
    content = [dict(text_node_id="content", start_utf16=0, end_utf16=9, quote_sha256=sha(body[:9]))]
    assert packet_quote("", content, revision) == "\n\n" + fenced(body[:9])
