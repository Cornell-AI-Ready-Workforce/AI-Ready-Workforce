"""The free-form fields of a served score serve no model confidence, at any depth (AGENTS.md)."""

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.entities import ReportModel, ScoreResultModel
from confidence_scan import confidence_leaks
from test_evidence_loops import _job_result
from test_scoring_export import _prepare_scored_session

# A stored steps_v1 row passes check_score_record with these keys: the schema does not fix the keys of
# objective_metrics, of a trigger impact or of a metric_value.
FREE_FORM = {
    "objective_metrics": {"modelConfidence": 0.7, "judge": {"levelCertainty": 2}},
    "trigger_codes": ["verification_gap"],
    "trigger_impacts": [{"code": "verification_gap", "confidence": 0.6}],
    "trigger_evidence": {"verification_gap": [{"source": "objective_metric", "detail": "No check.",
                                               "metric_value": {"confidence": 0.5}}]},
}


def _store_free_form_confidence(session_id):
    """Add FREE_FORM to the stored score row and to the report that embeds it, as a stored row may hold it."""
    with SessionLocal.begin() as db:
        row = db.scalars(select(ScoreResultModel).where(ScoreResultModel.session_id == session_id)).one()
        report = db.get(ReportModel, session_id)
        score = {**report.payload["score_result"], **FREE_FORM}
        score["objective_metrics"] = {**row.objective_metrics, **FREE_FORM["objective_metrics"]}
        row.objective_metrics, row.trigger_codes = score["objective_metrics"], FREE_FORM["trigger_codes"]
        row.trigger_impacts, row.trigger_evidence = FREE_FORM["trigger_impacts"], FREE_FORM["trigger_evidence"]
        report.payload = {**report.payload, "score_result": score}


def test_free_form_score_fields_serve_no_model_confidence(client, admin_headers, reviewer_headers,
                                                          candidate_headers):
    session_id = _prepare_scored_session(client, admin_headers, reviewer_headers, candidate_headers)
    _store_free_form_confidence(session_id)
    report = client.get(f"/v1/reports/{session_id}", headers=reviewer_headers).json()
    employer_report = client.get(f"/v1/employer/reports/{session_id}", headers=reviewer_headers).json()
    exported = client.post("/v1/exports", json={"session_id": session_id},
                           headers={**admin_headers, "Idempotency-Key": "free-form-export"})
    export_result = _job_result(client, exported.json()["job_id"], admin_headers)
    export_run = client.get(f"/v1/exports/{export_result['run_id']}", headers=admin_headers).json()
    interpret = client.post(f"/v1/reports/{session_id}/interpret", json={},
                            headers={**reviewer_headers, "Idempotency-Key": "free-form-interpretation"})
    interpretation_result = _job_result(client, interpret.json()["job_id"], reviewer_headers)
    view = client.get(f"/v1/reports/{session_id}/interpretations/{interpretation_result['view_id']}",
                      headers=reviewer_headers).json()
    entries = client.get("/v1/memory/entries", headers=reviewer_headers).json()["items"]
    interpretation_entries = [entry for entry in entries if entry["source_entity_type"] == "interpretation_view"]

    served = {
        "/v1/reports/{session_id}": report["score_result"],
        "/v1/employer/reports/{session_id}": employer_report["report"]["score_result"],
        "/v1/exports/{run_id}": export_run["json"]["score_result"],
        "/v1/jobs/{export_job_id}/result": export_result["json"]["score_result"],
        "/v1/reports/{session_id}/interpretations/{view_id}": view["breakdown"],
        "/v1/jobs/{interpretation_job_id}/result": interpretation_result["breakdown"],
    }
    for score in served.values():
        assert score["objective_metrics"]["query_error_rate"] == 0.5
    for score in list(served.values())[:4]:
        assert score["trigger_impacts"][0]["code"] == "verification_gap"
        assert score["trigger_evidence"]["verification_gap"][0]["detail"] == "No check."
    assert "query_error_rate" in interpretation_entries[0]["text_content"]
    leaks = {route: confidence_leaks(value) for route, value in
             {**served, "/v1/memory/entries": entries}.items() if confidence_leaks(value)}
    assert leaks == {}
    # The stored row keeps its keys: the operator candidate-data.zip exports score_results as stored.
    with SessionLocal() as db:
        stored = db.scalars(select(ScoreResultModel).where(ScoreResultModel.session_id == session_id)).one()
        assert stored.objective_metrics["modelConfidence"] == 0.7
