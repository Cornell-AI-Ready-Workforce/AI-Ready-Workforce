"""Read the result of an explicit completed score run, current or historical."""

from contextlib import nullcontext
from typing import Any, Callable

from sqlalchemy import and_, select

from app.models.entities import ScoreResultModel, ScoreRunModel
from app.repositories.sql_store_domains.values import _to_storage_key


def score_result_for_run(
    session_factory: Callable[[], Any],
    serialize_row: Callable[[Any], dict[str, Any]],
    session_id: Any,
    score_run_id: Any,
    *, db=None,
) -> dict[str, Any] | None:
    key = _to_storage_key(session_id)
    with (session_factory() if db is None else nullcontext(db)) as connection:
        row = connection.execute(
            select(ScoreResultModel)
            .join(
                ScoreRunModel,
                and_(
                    ScoreRunModel.tenant_id == ScoreResultModel.tenant_id,
                    ScoreRunModel.id == ScoreResultModel.score_run_id,
                ),
            )
            .where(ScoreResultModel.session_id == key)
            .where(ScoreResultModel.score_run_id == _to_storage_key(score_run_id))
            .where(ScoreRunModel.status == "completed")
            .limit(1)
        ).scalar_one_or_none()
        return serialize_row(row) if row is not None else None
