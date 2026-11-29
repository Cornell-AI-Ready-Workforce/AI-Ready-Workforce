import io
import json
from datetime import datetime, timezone
from zipfile import ZipFile

import pytest

from research_export_helpers import export_job, research_export_storage  # noqa: F401
from sqlalchemy import select, update

from app.db.session import SessionLocal
from app.models.events import EventLogModel
from app.models.sessions import SessionModel
from app.services import research_exports
from app.services.export_serialization import steps_record_exportable
from test_score_protocols import record
from test_ws19_research_exports import _seed_attempt_pair


@pytest.fixture
def ordered_export(client, admin_headers):
    run, session_ids = _seed_attempt_pair(client, admin_headers)
    payload = {"z": {"y": 1, "b": [{"z": "é\n", "a": 2}]}, "a": 3}
    with SessionLocal.begin() as db:
        session = db.get(SessionModel, session_ids[0])
        snapshot = dict(reversed(session.instrument_snapshot.items()))
        assert list(snapshot) != sorted(snapshot)
        # An order-only assignment compares equal; explicitly store the reordered JSON.
        db.execute(update(SessionModel).where(SessionModel.id == session.id).values(instrument_snapshot=snapshot))
        event = db.scalar(
            select(EventLogModel).where(
                EventLogModel.session_id == session_ids[0],
                EventLogModel.stream_position == 2,
            )
        )
        event.payload = payload
    return run["id"], session_ids[0], snapshot, payload


def _assert_record_order(body, *, sessions_path, events_path, session_id, snapshot, payload):
    with ZipFile(io.BytesIO(body)) as archive:
        for path in archive.namelist():
            if not path.endswith(".jsonl"):
                continue
            data = archive.read(path)
            assert not data or data.endswith(b"\n")
            for line in data.splitlines():
                row = json.loads(line)
                assert list(row) == sorted(row), path
                assert line == json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        sessions = [json.loads(line) for line in archive.read(sessions_path).splitlines()]
        session = next(row for row in sessions if row["id"] == session_id)
        events = [json.loads(line) for line in archive.read(events_path).splitlines()]
        event = next(row for row in events if row["session_id"] == session_id and row["stream_position"] == 2)
        assert json.dumps(session["instrument_snapshot"]) == json.dumps(snapshot)
        assert json.dumps(event["payload"]) == json.dumps(payload)


@pytest.mark.usefixtures("research_export_storage")
def test_raw_research_export_preserves_nested_order_and_repeatable_bytes(
    client, admin_headers, monkeypatch, ordered_export
):
    run_id, session_id, snapshot, payload = ordered_export
    # Only the generation timestamp changes between exports of unchanged data.
    monkeypatch.setattr(research_exports, "_generated_at", lambda: datetime(2026, 10, 15, tzinfo=timezone.utc))
    url = f"/v1/assessment-runs/{run_id}/research-export/raw"
    first = export_job(client, url, headers=admin_headers)
    second = export_job(client, url, headers=admin_headers)
    assert first.status_code == second.status_code == 200
    assert first.content == second.content
    _assert_record_order(
        first.content,
        sessions_path="records/sessions.jsonl",
        events_path="records/events.jsonl",
        session_id=session_id,
        snapshot=snapshot,
        payload=payload,
    )


def test_operator_candidate_export_preserves_nested_order(client, operator_headers, ordered_export):
    _, session_id, snapshot, payload = ordered_export
    response = client.get("/v1/operator/candidate-data.zip", headers=operator_headers)
    assert response.status_code == 200, response.text
    _assert_record_order(
        response.content,
        sessions_path="organizations/0001/tables/sessions.jsonl",
        events_path="organizations/0001/tables/event_logs.jsonl",
        session_id=session_id,
        snapshot=snapshot,
        payload=payload,
    )


# L536, L537: a steps_v1 record exports under the <scenario>_v<N> label of its scoring unit.
@pytest.mark.parametrize("label", ["recovery_day_v1", "unit_demo_v1", "generator_smoke_v12"])
def test_a_steps_record_exports_under_any_scenario_label(label):
    assert steps_record_exportable(record(version_label=label))


@pytest.mark.parametrize("label", ["draft_13", "Unit_demo_v1", "unit_demo_v0"])
def test_a_steps_record_with_a_label_outside_the_pattern_does_not_export(label):
    assert not steps_record_exportable(record(version_label=label))
