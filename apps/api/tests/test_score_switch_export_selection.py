"""Derived research exports select one serving score for a promoted session."""

import io
import json
from uuid import UUID
from zipfile import ZipFile

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.entities import ReportModel, ScoreResultModel, ScoreRunModel
from app.services.research_exports import _report_records, build_derived_research_export, packet_session_records
from research_export_helpers import export_job, research_export_storage  # noqa: F401
from test_score_switch import ORIGINAL, imported_pair, rows_bytes, switch
from test_score_version_import import bundle, post, registered_tenant  # noqa: F401

INVALID_SERVING = "research_export_score_switch_serving_invalid"


def history(client, operator_headers, monkeypatch, *, promote=True):
    first, second, run_id, chunk = imported_pair(client, operator_headers, monkeypatch)
    earlier = bundle(chunk["sessions"], chunk["family_ids"])
    response = post(client, operator_headers, earlier)
    assert response.status_code == 200, response.text
    if promote:
        response = switch(client, operator_headers, chunk)
        assert response.status_code == 200, response.text
    return first, second, run_id, chunk


def archive_rows(run_id):
    body = build_derived_research_export(run_id=UUID(run_id), tenant_id="tenant_a")
    with ZipFile(io.BytesIO(body)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        schema = json.loads(archive.read("schema/records.json"))
        records = {name: [json.loads(line) for line in archive.read(f"records/{name}.jsonl").splitlines()]
                   for name in ("scores", "score_runs")}
    return manifest, schema, records


def test_promoted_history_exports_one_score_and_run_per_session_with_filtered_manifest(client, operator_headers, monkeypatch):
    first, second, run_id, chunk = history(client, operator_headers, monkeypatch, promote=False)
    _, before_schema, before = archive_rows(run_id)
    assert len(before["scores"]) == len(before["score_runs"]) == 6
    assert switch(client, operator_headers, chunk).status_code == 200
    saved = rows_bytes("score_runs", "score_results")

    manifest, schema, records = archive_rows(run_id)

    assert schema["scores"]["columns"] == before_schema["scores"]["columns"]
    assert schema["score_runs"]["columns"] == before_schema["score_runs"]["columns"]
    for name in ("scores", "score_runs"):
        assert len(records[name]) == manifest["files"][f"records/{name}.jsonl"]["row_count"] == 2
        assert all(row.keys() == schema[name]["columns"].keys() for row in records[name])
    for session in (first, second):
        score = [row for row in records["scores"] if row["session_id"] == str(session.id)]
        run = [row for row in records["score_runs"] if row["session_id"] == str(session.id)]
        assert len(score) == len(run) == 1
        assert score[0]["score_run_id"] == run[0]["id"]
        assert (score[0]["served"], score[0]["run_mode"], score[0]["overall_score"]["raw_0_1"]) == (True, "live", 0.8)
        assert score[0]["session_record"]["version_label"] == "recovery_day_v3"
        assert score[0]["session_record"]["lab_run_id"] is None
        assert score[0]["scored_at"].replace("Z", "+00:00") == ORIGINAL.isoformat()
        assert run[0]["created_at"].replace("Z", "+00:00") == ORIGINAL.isoformat()
    assert rows_bytes(*saved) == saved


def test_unpromoted_history_keeps_all_score_and_run_rows(client, operator_headers, monkeypatch):
    first, second, _, _ = history(client, operator_headers, monkeypatch, promote=False)
    with SessionLocal() as db:
        expected_runs = set(db.scalars(select(ScoreRunModel.id)))
        expected_scores = set(db.scalars(select(ScoreResultModel.id)))
        records = _report_records(db, tenant_id="tenant_a", session_ids=[str(first.id), str(second.id)])
    assert {row["id"] for row in records["score_runs"]} == expected_runs
    assert {row["score_result_id"] for row in records["scores"]} == expected_scores
    assert len(expected_runs) == len(expected_scores) == 6
    assert sum(row["served"] for row in records["scores"]) == 2


def test_packet_session_records_keeps_history_and_serving_provenance(client, operator_headers, monkeypatch):
    first, second, _, _ = history(client, operator_headers, monkeypatch)
    session_ids = [str(first.id), str(second.id)]
    with SessionLocal() as db:
        expected_ids = set(db.scalars(select(ScoreResultModel.id)))
        records = packet_session_records(db, tenant_id="tenant_a", session_ids=session_ids,
                                         report_session_ids=session_ids)
    scores = records["scores"]
    assert {row["score_result_id"] for row in scores} == expected_ids
    assert len(scores) == 6
    served = [row for row in scores if row["served"]]
    assert len(served) == 2
    assert all(row["run_mode"] == "live" and row["scored_at"] == ORIGINAL for row in served)
    assert all(row["session_record"]["lab_run_id"] is None for row in served)


def test_foreign_session_ids_export_no_score_or_run(client, operator_headers, monkeypatch):
    first, second, _, _ = history(client, operator_headers, monkeypatch)
    with SessionLocal() as db:
        records = _report_records(db, tenant_id="tenant_b", session_ids=[str(first.id), str(second.id)])
    assert records == {"score_runs": [], "scores": [], "feedback_chat_messages": []}


def test_empty_session_selection_exports_no_score_or_run(client):
    with SessionLocal() as db:
        records = _report_records(db, tenant_id="tenant_a", session_ids=[])
    assert records == {"score_runs": [], "scores": [], "feedback_chat_messages": []}


@pytest.mark.parametrize("problem", ["pointer", "missing_report", "not_current", "not_completed", "missing_result"])
def test_promoted_serving_inconsistency_has_a_named_refusal(client, operator_headers, monkeypatch, problem):
    first, second, _, _ = history(client, operator_headers, monkeypatch)
    with SessionLocal.begin() as db:
        run = db.scalar(select(ScoreRunModel).where(ScoreRunModel.session_id == str(first.id), ScoreRunModel.is_current))
        report = db.get(ReportModel, str(first.id))
        if problem == "pointer":
            old = db.scalar(select(ScoreResultModel).where(ScoreResultModel.session_id == str(first.id),
                                                          ScoreResultModel.scoring_protocol == "moves_v1"))
            report.payload = {**report.payload, "score_result": {**report.payload["score_result"], "id": old.id}}
        elif problem == "missing_report":
            db.delete(report)
        elif problem == "not_current":
            run.is_current = False
        elif problem == "not_completed":
            run.status = "failed"
        else:
            db.delete(db.scalar(select(ScoreResultModel).where(ScoreResultModel.score_run_id == run.id)))
    with SessionLocal() as db, pytest.raises(ValueError, match=f"^{INVALID_SERVING}$"):
        _report_records(db, tenant_id="tenant_a", session_ids=[str(first.id), str(second.id)])
    with SessionLocal() as db, pytest.raises(ValueError, match=f"^{INVALID_SERVING}$"):
        packet_session_records(db, tenant_id="tenant_a", session_ids=[str(first.id), str(second.id)],
                               report_session_ids=[str(first.id)])


@pytest.mark.usefixtures("research_export_storage")
def test_research_job_preserves_the_named_pointer_refusal(client, operator_headers, admin_headers, monkeypatch):
    first, _, run_id, _ = history(client, operator_headers, monkeypatch)
    with SessionLocal.begin() as db:
        db.delete(db.get(ReportModel, str(first.id)))
    response = export_job(client, f"/v1/assessment-runs/{run_id}/research-export/derived", headers=admin_headers)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "failed_permanent"
    assert response.json()["error_code"] == INVALID_SERVING
