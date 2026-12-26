from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest

from app.repositories.runtime import session_repository
from research_export_helpers import export_job, research_export_storage as research_export_storage


@pytest.mark.usefixtures("research_export_storage")
def test_telemetry_raw_events_and_derived_session_totals(client, admin_headers):
    from test_ws19_research_exports import _archive, _jsonl, _seed_attempt_pair

    run, session_ids = _seed_attempt_pair(client, admin_headers)
    start = datetime(2026, 9, 7, tzinfo=timezone.utc)
    signals = [
        ("candidate_paste", {"target": "composer", "chars": 30, "lines": 2, "at_ms_from_start": 500}),
        ("candidate_paste", {"target": "editor", "chars": 100, "lines": 1, "at_ms_from_start": 800}),
        ("tab_visibility_changed", {"state": "hidden", "at_ms_from_start": 1000}),
        ("tab_visibility_changed", {"state": "hidden", "at_ms_from_start": 1100}),
        ("tab_visibility_changed", {"state": "visible", "at_ms_from_start": 3500}),
        ("tab_visibility_changed", {"state": "hidden", "at_ms_from_start": 5000}),
        ("window_focus_changed", {"state": "blurred", "at_ms_from_start": 1000}),
        ("window_focus_changed", {"state": "blurred", "at_ms_from_start": 1100}),
        ("window_focus_changed", {"state": "focused", "at_ms_from_start": 3500}),
    ]
    session_repository.append_events(UUID(session_ids[0]), [
        {"event_type": "session_started", "payload": {"source": "preflight_accepted"}, "occurred_at": start},
        {"event_type": "session_timebox_paused", "payload": {}, "occurred_at": start + timedelta(seconds=6)},
        {"event_type": "session_timebox_resumed", "payload": {}, "occurred_at": start + timedelta(seconds=8)},
        {"event_type": "session_submitted", "payload": {}, "occurred_at": start + timedelta(seconds=10)},
    ], producer="session_lifecycle")
    session_repository.append_events(UUID(session_ids[0]), [
        {"event_type": kind, "payload": payload} for kind, payload in signals
    ], producer="session_ingest")
    raw = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/raw", headers=admin_headers)
    assert raw.status_code == 200
    with _archive(raw) as archive:
        types = [row["event_type"] for row in _jsonl(archive, "records/events.jsonl")]
        assert "session_timebox_paused" in types and "session_timebox_resumed" in types
        exported = [row for row in _jsonl(archive, "records/events.jsonl") if row["event_type"] in {kind for kind, _ in signals}]
        assert [(row["event_type"], row["payload"]) for row in exported] == signals
    derived = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/derived", headers=admin_headers)
    assert derived.status_code == 200
    with _archive(derived) as archive:
        rows = {row["session_id"]: row for row in _jsonl(archive, "records/participant_context.jsonl")}
        expected = {"paste_count": 2, "paste_chars_max": 100, "paste_chars_total": 130,
                    "hidden_count": 2, "hidden_seconds_total": 5.5, "blurred_count": 1,
                    "paused_count": 1, "paused_seconds_total": 2.0}
        assert {key: rows[session_ids[0]][key] for key in expected} == expected
        assert {key: rows[session_ids[1]][key] for key in expected} == dict.fromkeys(expected, 0)


@pytest.mark.parametrize("submitted,expected", [(True, 12.5), (False, 2.5)])
def test_pause_totals_include_open_pause_only_through_submission(submitted, expected):
    from app.models.events import EventLogModel
    from app.services.research_export_telemetry import _telemetry_summary

    def event(kind, seconds, **payload):
        at = datetime(2026, 12, 13, tzinfo=timezone.utc) + timedelta(seconds=seconds)
        return EventLogModel(event_type=kind, occurred_at=at, payload=payload)

    events = [
        event("session_started", 0),
        event("session_timebox_started", 5),
        event("tab_visibility_changed", 6, state="hidden", at_ms_from_start=1000),
        event("session_timebox_paused", 7),
        event("session_timebox_resumed", 9.5),
        event("session_timebox_paused", 11),
        event("session_timebox_resumed", 10),
        event("session_timebox_paused", 20),
    ]
    if submitted:
        events.append(event("session_submitted", 30))
    summary = _telemetry_summary(events)
    assert summary["paused_count"] == 3
    assert summary["paused_seconds_total"] == expected
    assert summary["hidden_seconds_total"] == (11.5 if submitted else 0)


def test_pause_schema_and_readers(tmp_path):
    import json
    from uuid import uuid4
    from zipfile import ZipFile

    from app.services.agent_bundle_ab import read_verified_export
    from app.services.pilot_reconstruction import _read_archive
    from in_memory_research_export import in_memory_research_export
    from research_export_readme import EXPORT_README

    path = tmp_path / "derived.zip"
    path.write_bytes(in_memory_research_export(
        run_id=uuid4(), export_kind="derived", sessions=[], records={"participant_context": []},
    ))
    with ZipFile(path) as archive:
        assert archive.read("README.md").decode() == EXPORT_README
        columns = json.loads(archive.read("schema/records.json"))["participant_context"]["columns"]
        assert columns["paused_count"] == "INTEGER"
        assert columns["paused_seconds_total"] == "FLOAT"
        events = json.loads(archive.read("schema/events.json"))["events"]
        for name in ("session_timebox_paused", "session_timebox_resumed"):
            assert events[name]["allowed_producers"] == ["session_lifecycle"]
    assert read_verified_export(path, expected_kind="derived").manifest["export_schema_version"] == "1.12"
    assert _read_archive(path, "derived").manifest["export_schema_version"] == "1.12"
