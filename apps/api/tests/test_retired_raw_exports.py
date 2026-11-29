"""L539: the raw research export and the operator candidate-data export meet stored rows of a retired protocol.

A retired row or feedback entry keeps its ids and provenance, exports no score-bearing content and carries
score_status scoring_protocol_retired. A steps_v1 row stays unchanged. Synthetic data only.
"""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from helpers import create_frozen_session, persist_scored_result, steps_score
from research_export_helpers import export_job, research_export_storage  # noqa: F401
from retired_rows import (
    JOB_PAYLOAD, KEYLESS_RECEIPT_EXPORT, LEGACY, RETIRED, column_value, label, store_job, store_retired_score,
)
from sqlalchemy import select
from test_ws19_research_exports import _archive, _jsonl, _seed_attempt_pair

from app.db.session import SessionLocal
from app.models.entities import EmployerSessionViewModel, InterpretationViewModel, ScoreRunModel
from app.models.sessions import SessionModel
from app.schemas.contracts import Interpretation, Report

CODE = "scoring_protocol_retired"
# Stored feedback entries as the scorers left them: a served receipt {"text", "debrief"} of each retired kind and a
# moves content entry. A debrief of the None kind has no scoring_protocol key; its export keeps the 1.10 value.
STEPS_RECEIPT = {"text": "Overall: 4 out of 5.", "debrief": {"scoring_protocol": "steps_v1", "overall_score": 0.8}}
CONTENT = {
    **{f"{label(protocol)}-receipt": {"text": "Overall: 4 out of 5. Strong delegation.", "debrief": {
        "overall_score": 0.8, "fluency_sections": [{"key": "delegation", "score_out_of_5": 4}]}
        | ({} if protocol is None else {"scoring_protocol": protocol})} for protocol in RETIRED},
    "moves-content": {"version": "moves_content_v3", "report_id": "moves-content", "scoring_evidence": {
        "documents": {"memo": {"text": "Check the figures."}}}, "ai_misses": [{"reason": "Check the figures."}]},
    "steps-receipt": STEPS_RECEIPT,
}
EXPECTED = {
    **{f"{label(protocol)}-receipt": {"scoring_protocol": protocol, "score_status": CODE}
       for protocol in RETIRED if protocol is not None},
    "missing_key-receipt": json.loads(KEYLESS_RECEIPT_EXPORT),
    "moves-content": {"version": "moves_content_v3", "score_status": CODE},
    "steps-receipt": STEPS_RECEIPT,
}
SCORE_PROVENANCE = {"id", "tenant_id", "session_id", "score_run_id", "scoring_protocol", "scorer_version",
                    "rubric_version", "task_family_version", "model_id", "scored_at"}


def _store_content(session_id):
    with SessionLocal.begin() as db:
        db.get(SessionModel, str(session_id)).feedback_instance_content = CONTENT


@pytest.mark.usefixtures("research_export_storage")
def test_raw_research_export_cuts_retired_feedback_entries(client, admin_headers):
    run, session_ids = _seed_attempt_pair(client, admin_headers)
    _store_content(session_ids[0])

    response = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/raw", headers=admin_headers)

    assert response.status_code == 200, response.text
    with _archive(response) as archive:
        sessions = {row["id"]: row for row in _jsonl(archive, "records/sessions.jsonl")}
        members = [archive.read(name) for name in archive.namelist()]
        raw_sessions = archive.read("records/sessions.jsonl")
    assert sessions[session_ids[0]]["feedback_instance_content"] == EXPECTED
    assert b'"missing_key-receipt":' + KEYLESS_RECEIPT_EXPORT in raw_sessions
    assert not any(b"Strong delegation" in body or b"Check the figures" in body for body in members)


def test_operator_export_cuts_retired_score_rows(client):
    from app.services.platform_operator_exports import read_tenant_candidate_data

    sessions = {protocol: str(create_frozen_session(status="scored").id) for protocol in (*RETIRED, "steps_v1")}
    for protocol in RETIRED:
        store_retired_score(sessions[protocol], protocol=protocol)
    steps = steps_score(sessions["steps_v1"])
    persist_scored_result(steps.session_id, steps, report=Report(
        session_id=steps.session_id, score_result=steps, interpretation=Interpretation(summary="Synthetic summary.")))
    _store_content(sessions[LEGACY])
    with SessionLocal.begin() as db:
        for session_id in sessions.values():
            db.add(EmployerSessionViewModel(session_id=session_id, tenant_id="tenant_a", payload={"overall_score": 0.8},
                                            projection_version="1"))
            db.add(InterpretationViewModel(view_id=str(uuid4()), session_id=session_id, tenant_id="tenant_a",
                                           payload={"summary": "Scored 4 out of 5."}))
        runs = {session_id: run_id for session_id, run_id in db.execute(
            select(ScoreRunModel.session_id, ScoreRunModel.id).where(ScoreRunModel.session_id.in_(sessions.values())))}
    jobs = {protocol: store_job("score", session_id, request={}, result=JOB_PAYLOAD, run_id=runs[session_id])
            for protocol, session_id in sessions.items()}

    files = read_tenant_candidate_data("tenant_a")

    columns = {name: table["columns"] for name, table in json.loads(files["manifest.json"])["tables"].items()}
    rows = {name: {row["session_id"]: row for row in map(json.loads, files[f"tables/{name}.jsonl"].splitlines())}
            for name in ("score_runs", "score_results", "reports", "employer_session_views", "interpretation_views")}
    for name, by_session in rows.items():
        assert columns[name][-1] == "score_status" and all(list(row) == sorted(columns[name])
                                                            for row in by_session.values())
        assert by_session[sessions["steps_v1"]]["score_status"] is None
    for protocol in RETIRED:
        session_id = sessions[protocol]
        assert {name: by_session[session_id]["score_status"] for name, by_session in rows.items()} == dict.fromkeys(rows, CODE)
        score = rows["score_results"][session_id]
        assert {key for key, value in score.items() if value is not None} == SCORE_PROVENANCE | {"score_status"}
        assert (score["scoring_protocol"], score["score_run_id"]) == (
            column_value(protocol), rows["score_runs"][session_id]["id"])
        assert rows["score_runs"][session_id]["scorer_version"] == score["scorer_version"]
        for name in ("reports", "employer_session_views", "interpretation_views"):
            assert rows[name][session_id]["payload"] is None and rows[name][session_id]["created_at"]
    steps_row = rows["score_results"][sessions["steps_v1"]]
    assert (steps_row["overall_score"], steps_row["session_record"]["version_label"]) == (0.7, "recovery_day_v1")
    assert rows["reports"][sessions["steps_v1"]]["payload"]["score_result"]["scoring_protocol"] == "steps_v1"
    assert rows["employer_session_views"][sessions["steps_v1"]]["payload"] == {"overall_score": 0.8}
    exported = {row["id"]: row for row in map(json.loads, files["tables/sessions.jsonl"].splitlines())}
    assert exported[sessions[LEGACY]]["feedback_instance_content"] == EXPECTED
    assert b'"missing_key-receipt":' + KEYLESS_RECEIPT_EXPORT in files["tables/sessions.jsonl"]
    job_rows = {row["id"]: row for row in map(json.loads, files["tables/job_runs.jsonl"].splitlines())}
    assert columns["job_runs"][-1] == "score_status" and all(list(row) == sorted(columns["job_runs"])
                                                             for row in job_rows.values())
    assert {protocol: (job_rows[job_id]["result_payload"], job_rows[job_id]["score_status"], job_rows[job_id]["target_id"])
            for protocol, job_id in jobs.items()} == {
        **{protocol: (None, CODE, sessions[protocol]) for protocol in RETIRED},
        "steps_v1": (JOB_PAYLOAD, None, sessions["steps_v1"])}
    assert "score_status" not in columns["sessions"]


def test_operator_archive_cuts_retired_score_completions(client, operator_headers, monkeypatch):
    from app.db.analytics_outbox import emit_score_completion
    from app.services import platform_operator_exports

    retired_session, steps_session = (str(create_frozen_session(status="scored").id) for _ in range(2))
    store_retired_score(retired_session, protocol=LEGACY)
    steps = steps_score(steps_session)
    persist_scored_result(steps.session_id, steps)
    # Both sessions belong to candidate_1, so all completions share one cohort. The third completion matches no
    # exported score_results row, so it is retired too (fail closed).
    for scorer_version, rubric_version in (("0.36.0", "0.1.0"), (steps.scorer_version, steps.rubric_version),
                                           ("0123456789ab", steps.rubric_version)):
        emit_score_completion(
            tenant_id="tenant_a", candidate_id="candidate_1", scorer_version=scorer_version,
            rubric_record_id="test-rubric", rubric_version=rubric_version, rubric_owner_kind="global",
            overall_score=0.7, needs_human_review=True)
    monkeypatch.setattr(platform_operator_exports, "get_tenant_config",
                        lambda _tenant_id: SimpleNamespace(isolation_tier="shared"))

    response = client.get("/v1/operator/candidate-data.zip", headers=operator_headers)

    assert response.status_code == 200, response.text
    with _archive(response) as archive:
        rows = {row["scorer_version"]: row for row in _jsonl(archive, "analytics/analytics_score_completions.jsonl")}
        events = {row["source_id"]: row for row in _jsonl(archive, "analytics/analytics_delivery_events.jsonl")}
    scores = {version: (row["overall_score"], row["needs_human_review"], row["score_status"]) for version, row in rows.items()}
    retired = (None, None, CODE)
    assert scores == {"0.36.0": retired, steps.scorer_version: (0.7, True, None), "0123456789ab": retired}
    assert rows["0.36.0"]["rubric_version"] == "0.1.0" and rows["0.36.0"]["completed_at"]
    by_version = {version: events[row["id"]] for version, row in rows.items()}
    assert {version: (event["payload"]["overall_score"], event["payload"]["needs_human_review"], event["score_status"])
            for version, event in by_version.items()} == scores
    retired_event = by_version["0.36.0"]
    assert (retired_event["event_type"], retired_event["source_table"], retired_event["status"]) == (
        "score_completion", "analytics_score_completions", "pending")
    assert retired_event["created_at"] and retired_event["payload"]["rubric_version"] == "0.1.0"
    assert retired_event["payload"]["cohort_id"] == rows["0.36.0"]["cohort_id"]
