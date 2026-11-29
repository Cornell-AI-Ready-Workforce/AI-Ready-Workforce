from __future__ import annotations

import re

from app.projections.stream import StreamSlice, StreamSliceError, validate_stream_slice
from app.schemas.contracts import (
    InterpretationRequest,
    InterpretationView,
    ScoreResult,
    ScoringVersionLock,
)
from app.schemas.sessions import (
    Session,
)


def evidence_view(
    stream: StreamSlice,
    *,
    session: Session,
    score_result: ScoreResult,
    request: InterpretationRequest,
) -> InterpretationView:
    validate_stream_slice(stream)
    if str(session.id) != stream.session_id or session.tenant_id != stream.tenant_id:
        raise StreamSliceError("session_stream_mismatch")
    if str(score_result.session_id) != stream.session_id:
        raise StreamSliceError("score_result_stream_mismatch")

    def dimension_signature(key: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", key.casefold())

    dimension_keys_by_signature: dict[str, list[str]] = {}
    for dimension_key in score_result.dimension_scores:
        dimension_keys_by_signature.setdefault(dimension_signature(dimension_key), []).append(
            dimension_key
        )

    def canonical_dimension_key(key: str) -> str:
        matches = dimension_keys_by_signature.get(dimension_signature(key), [])
        if len(matches) != 1:
            raise StreamSliceError(f"interpretation_dimension_unknown_or_ambiguous:{key.strip()}")
        return matches[0]

    selected_dimensions = [
        canonical_dimension_key(key)
        for key in (request.focus_dimensions or list(score_result.dimension_scores.keys()))
    ]
    weight_overrides = {
        canonical_dimension_key(key): value for key, value in request.weight_overrides.items()
    }
    breakdown: dict = {
        "dimension_scores": {
            key: score_result.dimension_scores.get(key) for key in selected_dimensions
        },
        "objective_metrics": score_result.objective_metrics,
    }
    if request.include_sensitivity:
        breakdown["sensitivity_analysis"] = {
            "weighted_dimensions": {
                key: round(
                    float(score_result.dimension_scores.get(key, 0.0))
                    * float(weight_overrides.get(key, 1.0)),
                    3,
                )
                for key in selected_dimensions
            },
            "note": "Interpretive-only analysis. Scores are unchanged.",
        }
    return InterpretationView(
        session_id=session.id,
        focus_dimensions=selected_dimensions,
        include_sensitivity=request.include_sensitivity,
        weight_overrides=weight_overrides,
        breakdown=breakdown,
        caveats=[
            "Interpretation views do not mutate scoring outputs.",
            "Use scoring_version_lock to validate stable scoring provenance.",
        ],
        scoring_version_lock=ScoringVersionLock(
            scorer_version=score_result.scorer_version,
            rubric_version=score_result.rubric_version,
            task_family_version=score_result.task_family_version,
            model_id=score_result.model_id,
        ),
    )
