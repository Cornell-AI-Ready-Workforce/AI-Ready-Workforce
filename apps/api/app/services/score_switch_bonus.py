"""The original stored scores used by promoted run CSV bonus cells."""

from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import select

from app.db.router import get_session_for_tenant
from app.db.id_array import any_id
from app.models.entities import ScoreResultModel
from app.models.score_promotions import ScorePromotionModel

OriginalBonusScores = dict[str, tuple[str | None, int | None]]


def _shown_value(payload: object) -> int | None:
    if not isinstance(payload, dict):
        return None
    scores = payload.get("scores")
    if not isinstance(scores, dict):
        return None
    overall = scores.get("overall")
    if not isinstance(overall, dict):
        return None
    shown = overall.get("shown")
    return shown if type(shown) is int and 1 <= shown <= 5 else None


def original_bonus_scores(tenant_id: str, session_ids: Iterable[UUID]) -> OriginalBonusScores:
    with get_session_for_tenant(tenant_id) as db:
        rows = db.execute(select(
            ScorePromotionModel.session_id, ScoreResultModel.scoring_protocol, ScoreResultModel.session_record,
        ).outerjoin(
            ScoreResultModel,
            (ScoreResultModel.tenant_id == ScorePromotionModel.tenant_id) &
            (ScoreResultModel.session_id == ScorePromotionModel.session_id) &
            (ScoreResultModel.score_run_id == ScorePromotionModel.prior_run_id),
        ).where(
            ScorePromotionModel.tenant_id == tenant_id,
            ScorePromotionModel.session_id == any_id(map(str, session_ids)),
        )).all()
    return {session_id: (protocol, _shown_value(payload)) for session_id, protocol, payload in rows}


def promoted_bonus_status(original: OriginalBonusScores, session_ids: dict[int, UUID | None]) -> str | None:
    first, second = (original.get(str(session_ids.get(index))) for index in (1, 2))
    if first is None or second is None or first[0] != "moves_v1" or second[0] != "moves_v1":
        return None
    before, after = first[1], second[1]
    if before is None:
        return "incomplete_task1"
    if after is None:
        return "incomplete_task2"
    earned = after > before or before == after == 5
    return "improved" if earned else "not_improved"
