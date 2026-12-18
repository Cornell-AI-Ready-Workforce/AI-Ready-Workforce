"""Serving report identity checks and score summaries without report payloads."""
from sqlalchemy import Select, and_, case, func, select

from app.models.entities import ReportModel, ScoreResultModel, ScoreRunModel
from app.models.sessions import SessionModel
from app.models.score_promotions import ScorePromotionModel
from app.repositories.score_run_results import result_belongs_to_run
from app.schemas.score_protocols import is_retired_protocol


def serving_result_keys(tenant_id: str, *, session_ids=None):
    # Group once per session so flattened integrity predicates reuse the serving
    # result and existence check instead of repeating correlated lookups (#425).
    query = select(
        ScoreResultModel.session_id,
        func.min(ScoreResultModel.id).filter(ScoreRunModel.id.is_not(None)).label("serving_id"),
    ).outerjoin(ScoreRunModel, and_(
        result_belongs_to_run(),
        ScoreRunModel.tenant_id == tenant_id, ScoreRunModel.is_current.is_(True), ScoreRunModel.status == "completed",
    )).where(ScoreResultModel.tenant_id == tenant_id)
    if session_ids is not None:
        query = query.where(ScoreResultModel.session_id.in_(session_ids))
    return query.group_by(ScoreResultModel.session_id).subquery()


def serving_dimensions(tenant_id: str, *, session_ids=None):
    """One score per session, using the same result order as a single report."""
    keys = serving_result_keys(tenant_id, session_ids=session_ids)
    return select(
        ScoreResultModel.tenant_id,
        ScoreResultModel.session_id,
        ScoreResultModel.dimension_scores,
        ScoreResultModel.scoring_protocol,
    ).join(keys, and_(
        ScoreResultModel.session_id == keys.c.session_id,
        ScoreResultModel.id == keys.c.serving_id,
    )).where(ScoreResultModel.tenant_id == tenant_id)


def current_serving_reports(session_factory, session_ids, *, tenant_id: str) -> dict[str, dict]:
    # Import at call time because SQLStore owns the existing public error class.
    from app.repositories.sql_store import ScoreServingIntegrityError

    keys = session_ids if isinstance(session_ids, Select) else {str(key) for key in session_ids}
    if not isinstance(keys, Select) and not keys:
        return {}
    results = serving_result_keys(tenant_id, session_ids=None if isinstance(keys, Select) else keys)
    # Only a promoted run needs the original timestamp.
    # scored_at is non-null. A missing or ambiguous prior result yields NULL.
    prior_scored_at = select(func.max(ScoreResultModel.scored_at)).join(
        ScoreRunModel, result_belongs_to_run(),
    ).where(
        ScoreResultModel.tenant_id == tenant_id, ScoreResultModel.session_id == SessionModel.id,
        ScoreResultModel.score_run_id == ScorePromotionModel.prior_run_id,
        ScoreRunModel.status == "completed",
    ).having(func.count() == 1).correlate(SessionModel, ScorePromotionModel).scalar_subquery()
    query = select(
        SessionModel.id, ReportModel.session_id.label("report_session_id"), ReportModel.score_result_id,
        ScoreResultModel.id.label("result_id"), ScoreResultModel.scoring_protocol, ScoreResultModel.overall_score,
        case((ScorePromotionModel.session_id.is_not(None), prior_scored_at),
             else_=ScoreResultModel.scored_at).label("scored_at"),
        ScorePromotionModel.session_id.label("promotion_id"),
        ScoreResultModel.needs_human_review, ScoreResultModel.trigger_codes,
        results.c.session_id.is_not(None).label("any_result"),
    ).outerjoin(ReportModel, and_(
        ReportModel.tenant_id == tenant_id, ReportModel.session_id == SessionModel.id,
    )).outerjoin(results, results.c.session_id == SessionModel.id).outerjoin(ScoreResultModel, and_(
        ScoreResultModel.tenant_id == tenant_id, ScoreResultModel.session_id == SessionModel.id,
        ScoreResultModel.id == results.c.serving_id,
    )).outerjoin(ScorePromotionModel, and_(
        ScorePromotionModel.tenant_id == tenant_id, ScorePromotionModel.session_id == SessionModel.id,
        ScorePromotionModel.promoted_run_id == ScoreResultModel.score_run_id,
    )).where(SessionModel.tenant_id == tenant_id, SessionModel.id.in_(keys))
    summaries = {}
    with session_factory() as db:
        for row in db.execute(query):
            if row.promotion_id is not None and row.scored_at is None:
                raise ScoreServingIntegrityError("score_switch_prior_result_missing")
            if row.result_id is not None:
                if row.report_session_id is None:
                    raise ScoreServingIntegrityError(f"session {row.id} has a completed current result but no report")
                if row.score_result_id != row.result_id:
                    raise ScoreServingIntegrityError(
                        f"session {row.id} report tracks result {row.score_result_id!r}, but the "
                        f"serving result is {row.result_id!r}"
                    )
                retired = is_retired_protocol(row.scoring_protocol)
                summaries[row.id] = {"score_result": {
                    "id": row.result_id, "scoring_protocol": row.scoring_protocol, "scored_at": row.scored_at,
                    "overall_score": None if retired else row.overall_score,
                    "needs_human_review": None if retired else row.needs_human_review,
                    "trigger_codes": None if retired else row.trigger_codes,
                }}
            elif row.any_result:
                raise ScoreServingIntegrityError(f"session {row.id} has score results but no completed current run")
            elif row.report_session_id is not None:
                raise ScoreServingIntegrityError(f"session {row.id} has a report but no backing score result")
    return summaries
