"""Read the result of an explicit completed score run, current or historical."""

from contextlib import nullcontext
from typing import Any, Callable

from sqlalchemy import and_, select

from app.models.entities import ScoreResultModel, ScoreRunModel
from app.repositories.sql_store_domains.values import _to_storage_key


class ScoreServingIntegrityError(RuntimeError):
    """The stored results and report cannot identify one serving score."""


class AmbiguousScoreResult(ScoreServingIntegrityError):
    def __init__(self) -> None:
        super().__init__("served_score_ambiguous")


def result_belongs_to_run():
    # Both foreign keys include the tenant, but neither enforces that
    # the result and the run refer to the same session.
    return and_(
        ScoreRunModel.tenant_id == ScoreResultModel.tenant_id,
        ScoreRunModel.session_id == ScoreResultModel.session_id,
        ScoreRunModel.id == ScoreResultModel.score_run_id,
    )


def score_result_for_run(
    session_factory: Callable[[], Any],
    serialize_row: Callable[[Any], dict[str, Any]],
    session_id: Any,
    score_run_id: Any,
    *, db=None,
) -> dict[str, Any] | None:
    key = _to_storage_key(session_id)
    with (session_factory() if db is None else nullcontext(db)) as connection:
        rows = connection.scalars(
            select(ScoreResultModel)
            .join(
                ScoreRunModel,
                result_belongs_to_run(),
            )
            .where(ScoreResultModel.session_id == key)
            .where(ScoreResultModel.score_run_id == _to_storage_key(score_run_id))
            .where(ScoreRunModel.status == "completed")
            .limit(2)
        ).all()
        if len(rows) > 1:
            raise AmbiguousScoreResult()
        return serialize_row(rows[0]) if rows else None
