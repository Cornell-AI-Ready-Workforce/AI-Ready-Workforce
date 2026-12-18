"""The dimensions rule of a scoring unit (L760): a unit may name a subset of the 4 steps dimensions to score."""

from aiw_scoring.engine_api import ResolvedBinding, step_tiers

from app.schemas.score_protocols import STEPS_DIMENSIONS
from app.schemas.scoring_units import ScoringUnit
from app.services.scoring_unit_validation import ScoringUnitError


def check_dimensions(unit: ScoringUnit, resolved: ResolvedBinding) -> None:
    """Refuse a subset unit whose binding has a Task 2, and a named dimension with no scored step.

    The ScoringUnit schema already refuses an empty list, an unknown name and a repeat. A subset report has no
    overall score, so it has no Task 2 rise to report (steps_feedback). A named dimension needs at least one
    tiered step of the compiled rubric, so that its level rests on the unit's items.
    """
    if unit.dimensions is None:
        return
    if set(unit.dimensions) != STEPS_DIMENSIONS and set(resolved.facts) != {1}:
        raise ScoringUnitError('scoring_dimensions_task2:a unit that scores fewer than the 4 dimensions has only Task 1')
    scored = {dimension for dimension, _ in step_tiers(resolved.rubric).values()}
    for dimension in unit.dimensions:
        if dimension not in scored:
            raise ScoringUnitError(f'scoring_dimension_unscored:{dimension}')
