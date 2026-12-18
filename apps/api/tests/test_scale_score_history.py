"""A prior score from the scale workload is a resolvable, non-serving version."""
from contextlib import nullcontext

from sqlalchemy import select

from app.models.entities import ReportModel, ScoreResultModel, ScoreRunModel
from app.models.score_promotions import ScorePromotionModel
from app.repositories.serving_report_reads import current_serving_reports
from scripts import seed_scale
from test_hot_json_reads import projected_store as projected_store


def test_scale_prior_result_preserves_the_serving_version(projected_store):
    factory, ((sid, rid, _), (foreign, *_)) = projected_store
    with factory.begin() as db:
        seed_scale.seed_prior_result(db, tenant_id="tenant_a", session_id=sid)
        db.flush()
        switch = db.get(ScorePromotionModel, sid)
        assert db.get(ScorePromotionModel, foreign) is None
        prior = db.scalars(select(ScoreResultModel).where(ScoreResultModel.score_run_id == switch.prior_run_id)).one()
        assert prior.id != rid and prior.session_id == sid and prior.tenant_id == "tenant_a"
        assert not db.get(ScoreRunModel, prior.score_run_id).is_current
        assert switch.saved_report["score_result_id"] == switch.saved_report["payload"]["score_result"]["id"] == prior.id
        assert db.get(ReportModel, sid).payload["score_result"]["id"] == rid
        summary = current_serving_reports(lambda: nullcontext(db), [sid, foreign], tenant_id="tenant_a")
        assert list(summary) == [sid]
        assert summary[sid]["score_result"]["id"] == rid
