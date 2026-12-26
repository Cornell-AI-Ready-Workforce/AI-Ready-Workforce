"""Select serving versions for derived exports and present live provenance."""

from collections import defaultdict
from copy import deepcopy

from sqlalchemy import select

from app.models.entities import ReportModel
from app.models.score_promotions import ScorePromotionModel
from app.services.export_serialization import serialized_row, served_runs


def _stored_records(db, tenant_id, session_ids):
    # The record shapes and table registry stay with the research export schema.
    from app.services.research_exports import _ordered_rows

    if not session_ids:
        return [], [], []
    stored_runs = _ordered_rows(db, "score_runs", tenant_id=tenant_id, session_ids=session_ids)
    stored_scores = _ordered_rows(db, "scores", tenant_id=tenant_id, session_ids=session_ids)
    saved = db.scalars(select(ScorePromotionModel).where(ScorePromotionModel.tenant_id == tenant_id,
                                                        ScorePromotionModel.session_id.in_(session_ids))).all()
    if not saved:
        return stored_runs, stored_scores, saved

    # A scoring packet keeps history, but must agree with the export about the served run.
    reports = dict(db.execute(select(ReportModel.session_id, ReportModel.score_result_id).where(
        ReportModel.tenant_id == tenant_id, ReportModel.session_id.in_([row.session_id for row in saved]))).all())
    by_run = {row.id: row for row in stored_runs}
    current_by_session, scores_by_run = defaultdict(list), defaultdict(list)
    for row in stored_runs:
        if row.is_current:
            current_by_session[row.session_id].append(row)
    for row in stored_scores:
        scores_by_run[row.score_run_id].append(row)
    for promotion in saved:
        current = current_by_session[promotion.session_id]
        results = scores_by_run[promotion.promoted_run_id]
        original = scores_by_run[promotion.prior_run_id]
        prior = by_run.get(promotion.prior_run_id)
        if (len(current) != 1 or current[0].id != promotion.promoted_run_id or current[0].status != "completed"
                or len(results) != 1 or results[0].session_id != promotion.session_id
                or reports.get(promotion.session_id) != results[0].id
                or prior is None or prior.session_id != promotion.session_id
                or len(original) != 1 or original[0].session_id != promotion.session_id):
            raise ValueError("research_export_score_switch_serving_invalid")
    return stored_runs, stored_scores, saved


def report_records(db, *, tenant_id: str, session_ids: list[str]):
    """score_runs, scores and feedback_chat_messages rows. Each scores row carries its run's served flag and mode."""
    stored_runs, stored_scores, saved = _stored_records(db, tenant_id, session_ids)
    promoted_runs = {row.promoted_run_id for row in saved}
    promoted_sessions = {row.session_id for row in saved}
    runs = [row for row in stored_runs if row.session_id not in promoted_sessions or row.id in promoted_runs]
    scores = [row for row in stored_scores if row.session_id not in promoted_sessions or row.score_run_id in promoted_runs]
    return _presented_records(db, tenant_id, session_ids, runs, scores, promoted_runs)


def packet_history_records(db, *, tenant_id: str, session_ids: list[str]):
    """Packets retain score history; their caller selects the served score."""
    runs, scores, saved = _stored_records(db, tenant_id, session_ids)
    promoted_runs = {row.promoted_run_id for row in saved}
    return _presented_records(db, tenant_id, session_ids, runs, scores, promoted_runs)


def _presented_records(db, tenant_id, session_ids, stored_runs, stored_scores, promoted_runs):
    from app.services.research_exports import _score_record, _serialized

    runs = [serialized_row(row) for row in stored_runs]
    scores = [_score_record(row) for row in stored_scores]
    for run in runs:
        if run["id"] in promoted_runs:
            run["mode"] = "live"
    for score in scores:
        if score["score_run_id"] in promoted_runs:
            score["session_record"] = {**deepcopy(score["session_record"]), "lab_run_id": None}
    served = served_runs(runs)
    return {"score_runs": runs, "scores": [{**row, **served[row["score_run_id"]]} for row in scores],
            **_serialized(db, ("feedback_chat_messages",), tenant_id=tenant_id, session_ids=session_ids)}


def presented_archive_record(row, record, promotion):
    if row.__tablename__ == "score_runs" and row.id == promotion.promoted_run_id:
        return {**record, "mode": "live"}
    if row.__tablename__ == "score_results" and row.score_run_id == promotion.promoted_run_id:
        return {**record, "session_record": {**record["session_record"], "lab_run_id": None}}
    return record
