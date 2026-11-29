"""A/B packets bind a consumed source_html_v1 quote; its quote_verified stays out of the Assistant packet."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.content.candidate_workspace_identity import workspace_content_hash
from app.services.agent_bundle_ab import ExportValidationError, build_ab_packets, qualify_export_pair, read_verified_export
from html_format_helpers import SOURCE, quote_segment, stamped_source_metadata
from test_agent_bundle_ab import _pair, _write_export


def _source_export(tmp_path: Path, segments: list[dict], *, source: bool = True) -> dict:
    raw, derived, _raw_sha, derived_sha = _pair(tmp_path)
    records = read_verified_export(raw, expected_kind="raw").records
    revision = records["artifact_revisions"][0]
    if source:
        records["artifacts"][0].update(artifact_type="html", title="dashboard.html")
        revision.update(content=SOURCE, metadata=stamped_source_metadata(path="sources/dashboard.html"))
    revision["content_hash"] = workspace_content_hash(revision["content"])
    item = records["workspace_context_items"][0]
    item.update(source_content_hash=revision["content_hash"], segments=segments)
    for event in records["events"]:
        event["stream_position"] += 1
    records["events"].insert(0, {
        **records["events"][0], "stream_position": 1, "event_type": "context_added_to_chat",
        "producer": "candidate_workspace", "actor": "candidate",
        "payload": {"context_item_id": "ctx-1", "source_kind": "artifact_revision", "source_id": "artifact-1",
                    "source_revision_id": "rev-1", "segment_count": 1,
                    "quote_verified": segments[0].get("quote_verified", True)}})
    records["events"].sort(key=lambda event: event["stream_position"])
    source_raw = tmp_path / "source-raw.zip"
    raw_sha = _write_export(source_raw, kind="raw", run_id="run-1", rows=records)
    pair = qualify_export_pair(source_raw, derived, raw_archive_sha256=raw_sha, derived_archive_sha256=derived_sha,
                               completed_at="2026-08-29T12:10:00+00:00")
    return build_ab_packets(pair, source_sha="a" * 40).assistant_packets[0]


@pytest.mark.parametrize(("quote", "verified"), [("Revenue", True), ("Text the person typed", False)])
def test_packet_binds_a_consumed_source_quote_without_its_verification(tmp_path, quote, verified):
    packet = _source_export(tmp_path, [{**quote_segment(quote), "quote_verified": verified}])

    [context] = packet["consumed_context"]
    assert context["segments"] == [quote_segment(quote)]
    assert context["resolved_quote"] == quote
    assert "quote_verified" not in json.dumps(packet)


@pytest.mark.parametrize(("segments", "error"), [
    ([{**quote_segment("Revenue"), "quote_sha256": "0" * 64}], "context_quote_hash_mismatch"),
    ([{**quote_segment("Revenue"), "quote": "  Revenue "}], "context_quote_hash_mismatch"),
    ([{**quote_segment(" "), "quote": ""}], "context_quote_hash_mismatch"),
    ([quote_segment("x" * 4_001)], "context_quote_hash_mismatch"),
    ([{**quote_segment("Revenue"), "quote_verified": "yes"}], "context_range_invalid"),
    ([{**quote_segment("Revenue"), "start_utf16": 0}], "context_range_invalid"),
    ([quote_segment("Revenue"), quote_segment("Plan")], "context_range_invalid"),
])
def test_packet_refuses_an_invalid_source_quote(tmp_path, segments, error):
    with pytest.raises(ExportValidationError, match=error):
        _source_export(tmp_path, segments)


def test_packet_refuses_a_quote_segment_on_a_file_that_is_not_a_source(tmp_path):
    with pytest.raises(ExportValidationError, match="context_range_invalid"):
        _source_export(tmp_path, [quote_segment("Initial")], source=False)
