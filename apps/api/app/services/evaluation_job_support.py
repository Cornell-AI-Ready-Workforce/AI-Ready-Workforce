"""Scoring instrument helpers and the late evaluator provider patch seam."""

from __future__ import annotations

from typing import Any, NotRequired, TypedDict, Unpack

from app.providers.contracts import EvaluatorProvider
from app.schemas.cases import Rubric, RubricDimension
from app.schemas.sessions import Session
from app.services.instrument_snapshot import InstrumentSnapshotError


class EvaluatorProviderKwargs(TypedDict):
    tenant_id: str
    model_override: NotRequired[str | None]
    reasoning_effort: NotRequired[str | None]
    thinking_budget_tokens: NotRequired[int | None]
    max_retries: NotRequired[int | None]


def get_evaluator_provider(**kwargs: Unpack[EvaluatorProviderKwargs]) -> EvaluatorProvider:
    """Resolve the jobs-module patch seam separately for every provider creation."""
    from app.services import jobs

    return jobs.get_evaluator_provider(**kwargs)


def _raw_content_opted_in(session: Session) -> bool:
    return bool(session.policy.get("raw_content_opt_in", False)) if isinstance(session.policy, dict) else False


def _score_run_lineage(
    *,
    rubric: Rubric,
    instrument_snapshot: dict[str, Any],
    template_id: Any,
) -> tuple[Any, str | None]:
    """Build score-run provenance solely from the frozen session instrument."""
    from app.services.score_run import RubricProvenance

    raw_frozen_template_id = instrument_snapshot.get("assessment_template_id")
    frozen_template_id = (
        str(raw_frozen_template_id).strip()
        if raw_frozen_template_id is not None
        and str(raw_frozen_template_id).strip()
        else None
    )
    requested_template_id = (
        str(template_id).strip()
        if template_id is not None and str(template_id).strip()
        else None
    )
    if requested_template_id is not None and requested_template_id != frozen_template_id:
        raise InstrumentSnapshotError(
            "score_template_id_mismatch_frozen_instrument"
        )
    frozen_rubric = instrument_snapshot.get("rubric")
    if not isinstance(frozen_rubric, dict):
        raise InstrumentSnapshotError("session_instrument_snapshot_malformed:rubric")
    rubric_record_id = str(rubric.id)
    owner_tenant_id = frozen_rubric.get("owner_tenant_id")
    if owner_tenant_id is not None and not isinstance(owner_tenant_id, str):
        raise InstrumentSnapshotError(
            "session_instrument_snapshot_malformed:rubric_owner"
        )
    resolved = RubricProvenance(
        rubric_record_id=rubric_record_id,
        version=rubric.version,
        owner_tenant_id=owner_tenant_id,
    )
    return resolved, frozen_template_id


def _rubric_with_oral_dimension(rubric: Rubric | None, *, oral_weight: float) -> Rubric | None:
    if rubric is None:
        return None

    normalized_oral_weight = max(0.0, min(1.0, round(float(oral_weight), 3)))
    if normalized_oral_weight <= 0:
        return rubric

    dimensions = [dimension.model_copy(deep=True) for dimension in rubric.dimensions]
    oral_dimension = next((dimension for dimension in dimensions if dimension.key == "oral_communication"), None)
    if oral_dimension is None:
        oral_dimension = RubricDimension(
            key="oral_communication",
            anchor="Presents findings clearly and defends recommendations with concise, evidence-linked answers.",
            evaluation_points=[
                "Presents the main recommendation without burying the conclusion",
                "Connects claims back to evidence or assumptions",
                "Handles probing follow-up questions without losing clarity",
            ],
            evidence_signals=["presentation transcript", "follow-up transcript", "timed completion"],
            common_failure_modes=["rambling answer", "cannot defend recommendation", "evidence-free response"],
            score_bands={
                "1": "Presentation is unclear and follow-up answers are unsupported",
                "3": "Presentation is understandable with partial defense under probing",
                "5": "Presentation is concise, confident, and resilient to follow-up questions",
            },
            weight=normalized_oral_weight,
        )
        dimensions.append(oral_dimension)

    non_oral_dimensions = [dimension for dimension in dimensions if dimension.key != "oral_communication"]
    remaining_weight = max(0.0, 1.0 - normalized_oral_weight)
    total_non_oral_weight = sum(max(0.0, float(dimension.weight)) for dimension in non_oral_dimensions)
    if non_oral_dimensions:
        if total_non_oral_weight > 0:
            for dimension in non_oral_dimensions:
                dimension.weight = round(max(0.0, float(dimension.weight)) * remaining_weight / total_non_oral_weight, 3)
        else:
            equal_weight = round(remaining_weight / len(non_oral_dimensions), 3)
            for dimension in non_oral_dimensions:
                dimension.weight = equal_weight
    oral_dimension.weight = normalized_oral_weight
    return rubric.model_copy(update={"dimensions": dimensions})
