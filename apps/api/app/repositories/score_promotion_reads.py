"""Live score presentation for a stored version made current by an operator."""

from copy import deepcopy

from sqlalchemy import select

from app.models.entities import ReportModel
from app.models.score_promotions import ScorePromotionModel


def serving_score_payload(db, result, payload):
    if not isinstance(result.session_record, dict) or not result.session_record.get("lab_run_id"):
        return payload
    saved = db.scalar(select(ScorePromotionModel).where(
        ScorePromotionModel.tenant_id == result.tenant_id,
        ScorePromotionModel.session_id == result.session_id,
        ScorePromotionModel.promoted_run_id == result.score_run_id))
    if saved is None:
        from app.repositories.sql_store import ScoreServingIntegrityError

        raise ScoreServingIntegrityError("score_switch_promotion_missing")
    report = db.scalar(select(ReportModel).where(ReportModel.tenant_id == result.tenant_id,
                                                 ReportModel.session_id == result.session_id))
    if report is None or report.score_result_id != result.id:
        from app.repositories.sql_store import ScoreServingIntegrityError

        raise ScoreServingIntegrityError("score_switch_report_mismatch")
    return deepcopy(report.payload["score_result"])
