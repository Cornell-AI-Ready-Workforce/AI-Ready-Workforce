"""Serving score and report identity checks, score summaries and optional export scores."""
from collections.abc import Iterator
from typing import Any

from sqlalchemy import Select, and_, case, func, select

from app.db.id_array import any_id
from app.models.entities import ReportModel, ScoreResultModel, ScoreRunModel
from app.models.sessions import SessionModel
from app.models.score_promotions import ScorePromotionModel
from app.repositories.score_run_results import AmbiguousScoreResult, ScoreServingIntegrityError, result_belongs_to_run
from app.schemas.score_protocols import is_retired_protocol


def _serving_identity():
    # Count only matching current runs. Keep history in the outer join so
    # readers can distinguish an unscored session from a broken current link.
    count = func.count(ScoreRunModel.id)
    only_id = func.max(ScoreResultModel.id).filter(ScoreRunModel.id.is_not(None))
    return select(
        count.label("serving_count"),
        case((count == 1, only_id)).label("serving_id"),
    ).select_from(ScoreResultModel).outerjoin(ScoreRunModel, and_(
        result_belongs_to_run(),
        ScoreRunModel.is_current.is_(True), ScoreRunModel.status == "completed",
    ))


def session_result_key(session_id: str):
    """One aggregate row, including when the tenant-scoped session has no results."""
    return _serving_identity().add_columns(
        func.count(ScoreResultModel.id).label("result_count"),
    ).where(ScoreResultModel.session_id == session_id).subquery()


def serving_result_keys(tenant_id: str, *, session_ids=None):
    # Group once so report integrity checks reuse the same lookup (#425).
    query = _serving_identity().add_columns(
        ScoreResultModel.tenant_id, ScoreResultModel.session_id,
    ).where(ScoreResultModel.tenant_id == tenant_id)
    if session_ids is not None:
        query = query.where(ScoreResultModel.session_id.in_(session_ids) if isinstance(session_ids, Select)
                            else ScoreResultModel.session_id == any_id(session_ids))
    return query.group_by(ScoreResultModel.tenant_id, ScoreResultModel.session_id).subquery()


def serving_dimensions(tenant_id: str, *, session_ids=None):
    """Keep ambiguous sessions visible to the caller without choosing either score."""
    keys = serving_result_keys(tenant_id, session_ids=session_ids)
    return select(
        keys.c.tenant_id, keys.c.session_id, keys.c.serving_count,
        ScoreResultModel.dimension_scores,
        ScoreResultModel.scoring_protocol,
    ).select_from(keys).outerjoin(ScoreResultModel, and_(
        ScoreResultModel.tenant_id == keys.c.tenant_id,
        ScoreResultModel.session_id == keys.c.session_id,
        ScoreResultModel.id == keys.c.serving_id,
    )).where(keys.c.serving_count > 0)


def current_serving_reports(session_factory, session_ids, *, tenant_id: str, include_score: bool = False) -> dict[str, dict]:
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
        results.c.serving_count,
        results.c.session_id.is_not(None).label("any_result"),
    ).outerjoin(ReportModel, and_(
        ReportModel.tenant_id == tenant_id, ReportModel.session_id == SessionModel.id,
    )).outerjoin(results, results.c.session_id == SessionModel.id).outerjoin(ScoreResultModel, and_(
        ScoreResultModel.tenant_id == tenant_id, ScoreResultModel.session_id == SessionModel.id,
        ScoreResultModel.id == results.c.serving_id,
    )).outerjoin(ScorePromotionModel, and_(
        ScorePromotionModel.tenant_id == tenant_id, ScorePromotionModel.session_id == SessionModel.id,
        ScorePromotionModel.promoted_run_id == ScoreResultModel.score_run_id,
    )).where(SessionModel.tenant_id == tenant_id,
             SessionModel.id.in_(keys) if isinstance(keys, Select) else SessionModel.id == any_id(keys))
    if include_score:
        # CSV levels and the cohort integrity check must use the same serving result.
        query = query.add_columns(ReportModel.payload["score_result"].label("export_score"))
    summaries = {}
    with session_factory() as db:
        for row in db.execute(query):
            if row.serving_count is not None and row.serving_count > 1:
                raise AmbiguousScoreResult()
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
                if include_score and not retired:
                    if not isinstance(row.export_score, dict) or row.export_score.get("id") != row.result_id:
                        raise ScoreServingIntegrityError("export_score_result_mismatch")
                    summaries[row.id]["export_score"] = row.export_score
            elif row.any_result:
                raise ScoreServingIntegrityError(f"session {row.id} has score results but no completed current run")
            elif row.report_session_id is not None:
                raise ScoreServingIntegrityError(f"session {row.id} has a report but no backing score result")
    return summaries


def _snapshot(db) -> None:
    # A promotion reversal between two reads must not look like a broken score.
    if db.get_bind().dialect.name == "postgresql" and not db.in_transaction():
        db.connection(execution_options={"isolation_level": "REPEATABLE READ"})


def _score_payload(db, serialize, session_id: str, serving_count: int, result) -> dict[str, Any]:
    from app.repositories.score_promotion_reads import serving_score_payload

    if serving_count > 1:
        raise AmbiguousScoreResult()
    if result is None:
        raise ScoreServingIntegrityError(f"session {session_id} has score results but no completed current run")
    return serving_score_payload(db, result, serialize(result))


def current_score_result(session_factory, serialize, session_id: str) -> dict[str, Any] | None:
    identity = session_result_key(session_id)
    with session_factory() as db:
        _snapshot(db)
        result, serving_count, total = db.execute(
            select(ScoreResultModel, identity.c.serving_count, identity.c.result_count)
            .select_from(identity).outerjoin(ScoreResultModel, and_(
                ScoreResultModel.session_id == session_id, ScoreResultModel.id == identity.c.serving_id,
            ))
        ).one()
        return _score_payload(db, serialize, session_id, serving_count, result) if total else None


def current_score_results(
    session_factory, serialize, session_ids: set[str], *, tenant_id: str,
) -> Iterator[tuple[str, dict[str, Any]]]:
    # The ids filter the rows here, not in SQL: a tenant can have more sessions
    # than a statement can have parameters.
    identity = serving_result_keys(tenant_id)
    with session_factory() as db:
        _snapshot(db)
        for session_id, serving_count, result in db.execute(
            select(identity.c.session_id, identity.c.serving_count, ScoreResultModel)
            .select_from(identity).outerjoin(ScoreResultModel, and_(
                ScoreResultModel.tenant_id == tenant_id, ScoreResultModel.id == identity.c.serving_id,
            )).execution_options(yield_per=500)
        ):
            if session_id in session_ids:
                yield session_id, _score_payload(db, serialize, session_id, serving_count, result)
