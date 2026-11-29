"""L553: the "Person added" entry shows the quoted text of its context item (invented rows)."""

import hashlib

import pytest

from aiw_scoring.packet_builder import _Packet
from aiw_scoring.packet_quotes import UNVERIFIED_QUOTE_LINE
from aiw_scoring.packets import Trace
from aiw_scoring.rating_packet import parse_packet

HEAD = "**F1** · 01:00 · Person added {} to the chat"
OUTPUT = (
    '<!DOCTYPE html><html data-profile="document"><head><title></title></head><body>'
    '<main data-doc><p data-id="p1">Badge at <strong>09:00</strong> 🎫 sharp</p>'
    '<p data-id="p2">Lunch<br>at noon</p></main></body></html>'
)


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def span(node, text, start, end):
    """A range segment as the platform stores it: UTF-16 offsets and the sha256 of the slice."""
    piece = text.encode("utf-16-le")[start * 2 : end * 2].decode("utf-16-le")
    return dict(text_node_id=node, start_utf16=start, end_utf16=end, quote_sha256=sha(piece))


def entry(item, *, content=OUTPUT, mode="output_html_v1", message="I booked the hall."):
    kind = item["source_kind"]
    rid = "rev" if kind == "artifact_revision" else None
    trace = Trace(
        artifacts={"doc": {"artifact_id": "doc", "title": "sources/Policy", "status": "source"}},
        revisions={
            "rev": {"artifact_id": "doc", "content": content, "metadata": {"content_mode": mode}}
        },
        messages={"a1": {"message_id": "a1", "body": message}},
        context_items={"q1": {"context_item_id": "q1", "source_revision_id": rid, **item}},
    )
    payload = dict(context_item_id="q1", source_kind=kind, source_revision_id=rid)
    return _Packet(trace, None).entries(
        {"event_type": "context_added_to_chat", "payload": payload}, "01:00"
    )[0]


def source_quote(quote, verified, **changes):
    """A stored source_html_v1 quote segment: the normalized quote, its sha256, quote_verified."""
    segment = dict(quote=quote, quote_sha256=sha(str(quote)), quote_verified=verified)
    return dict(source_kind="artifact_revision", segments=[segment | changes])


def test_a_verified_source_quote_is_fenced_under_the_entry():
    item = source_quote("Complete privacy training first.", True)
    expected = HEAD.format("sources/Policy") + "\n\n```text\nComplete privacy training first.\n```"
    assert entry(item, mode="source_html_v1") == expected


def test_an_unverified_source_quote_is_kept_and_marked():
    text = entry(source_quote("Training is optional.", False), mode="source_html_v1")
    assert text.endswith("```text\nTraining is optional.\n```\n\n" + UNVERIFIED_QUOTE_LINE)
    packet = parse_packet(f"# Rater packet, Task 1\n\n## Trace\n\n{text}\n")
    act = packet["trace"][0]
    assert (act["kind"], act["body"], act["notes"]) == (
        "added_to_chat",
        "Training is optional.",
        [UNVERIFIED_QUOTE_LINE],
    )


@pytest.mark.parametrize(
    "item,missing",
    [
        (source_quote(None, True), "MISSING: context item q1 quote was purged"),
        (None, "MISSING: context item q1 is not in workspace_context_items"),
    ],
)
def test_a_purged_or_absent_item_is_a_missing_line(item, missing):
    if item is None:
        trace = Trace(artifacts={}, revisions={})
        builder = _Packet(trace, None)
        payload = {"context_item_id": "q1", "source_revision_id": None}
        text = builder.entries({"event_type": "context_added_to_chat", "payload": payload}, "")[0]
        assert builder.stats.missing["context"] == 1
    else:
        text = entry(item, mode="source_html_v1")
    assert text.endswith("\n\n" + missing)


def test_html_element_ranges_join_as_the_platform_joins_them():
    first, second = "Badge at 09:00 🎫 sharp", "Lunch\nat noon"
    item = dict(
        source_kind="artifact_revision",
        source_revision_id="rev",
        segments=[span("p1", first, 9, 17), span("p2", second, 0, 13)],
    )
    assert entry(item).endswith("```text\n09:00 🎫\n…\nLunch\nat noon\n```")


def test_document_block_plain_text_and_ai_message_ranges():
    document = dict(
        schema_version="document_v1",
        blocks=[dict(block_id="b1", block_type="paragraph", text="Room B, 11 people.")],
    )
    block = dict(source_kind="artifact_revision", segments=[span("b1", "Room B, 11 people.", 0, 6)])
    assert entry(block, content=document, mode="document_v1").endswith("```text\nRoom B\n```")
    plain = dict(source_kind="artifact_revision", segments=[span("content", "Book it.", 0, 4)])
    assert entry(plain, content="Book it.", mode=None).endswith("```text\nBook\n```")
    message = dict(
        source_kind="assistant_message",
        source_id="a1",
        source_revision_id=None,
        segments=[span("message-body", "I booked the hall.", 2, 8)],
    )
    assert entry(message).endswith("```text\nbooked\n```")
    assert entry(message, message=None).endswith("\n\nMISSING: message a1 body")


def test_a_purged_source_revision_is_a_missing_line():
    item = dict(source_kind="artifact_revision", segments=[span("p2", "Lunch", 0, 5)])
    assert entry(item, content=None).endswith("\n\nMISSING: revision rev content was purged")


@pytest.mark.parametrize(
    "segment,error",
    [
        (span("p2", "Lunch", 0, 5) | {"quote_sha256": sha("Lun")}, "context_item_quote_mismatch"),
        (span("p9", "Lunch", 0, 5), "context_item_range_invalid"),
        (span("p2", "Lunch", 0, 99), "context_item_range_invalid"),
    ],
)
def test_a_range_that_does_not_match_its_source_raises(segment, error):
    item = dict(source_kind="artifact_revision", segments=[segment])
    with pytest.raises(ValueError, match=f"^{error}$"):
        entry(item)


@pytest.mark.parametrize(
    "item",
    [
        source_quote("Text.", None),
        source_quote("Text.", True, quote_sha256=sha("Other text.")),
        source_quote("Two  spaces.", True),
        source_quote(" Leading space.", True),
        source_quote("x" * 4001, True),
        source_quote("", True),
        source_quote(7, True),
        source_quote("Text.", True, extra=1),
        source_quote(None, True, quote_sha256=None),
        dict(
            source_kind="artifact_revision",
            segments=[source_quote("A.", True)["segments"][0]] * 2,
        ),
    ],
    ids=[
        "verified_missing", "hash", "spaces", "untrimmed", "long", "empty", "type", "key",
        "purged_hash", "two",
    ],
)
def test_a_corrupt_source_quote_raises(item):
    with pytest.raises(ValueError, match="^context_item_source_quote_invalid$"):
        entry(item, mode="source_html_v1")


@pytest.mark.parametrize(
    "segments", [[], None, "segments", [["p2"]], [span("p2", "Lunch", 0, 5)] * 21]
)
def test_a_segment_list_the_platform_refuses_raises(segments):
    with pytest.raises(ValueError, match="^context_item_segments_invalid$"):
        entry(dict(source_kind="artifact_revision", segments=segments))


@pytest.mark.parametrize(
    "segment,error",
    [
        ({key: value for key, value in span("p2", "Lunch", 0, 5).items() if key != "text_node_id"},
         "context_item_range_invalid"),
        ({key: value for key, value in span("p2", "Lunch", 0, 5).items() if key != "end_utf16"},
         "context_item_range_invalid"),
        ({key: value for key, value in span("p2", "Lunch", 0, 5).items() if key != "quote_sha256"},
         "context_item_quote_mismatch"),
        (span("p1", "Badge at 09:00 🎫 sharp", 5, 6), "context_item_range_invalid"),
    ],
    ids=["no_node", "no_end", "no_hash", "blank_slice"],
)
def test_a_range_with_a_missing_key_or_a_blank_slice_raises_a_named_code(segment, error):
    with pytest.raises(ValueError, match=f"^{error}$"):
        entry(dict(source_kind="artifact_revision", segments=[segment]))
