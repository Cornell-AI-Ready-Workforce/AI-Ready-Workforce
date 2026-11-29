from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from statistics import median
from typing import Any

from pydantic import ValidationError

from app.schemas.contracts import ReviewerDimensionScore


@dataclass(frozen=True)
class HumanVsModelAgreement:
    agreement: float | None
    compared_dimensions: int
    excluded_dimensions: int


def reviewer_dimension_score_map(payload: dict[str, Any]) -> dict[str, float]:
    raw_scores = payload.get("dimension_scores")
    if not isinstance(raw_scores, list):
        return {}
    scores: dict[str, float] = {}
    for item in raw_scores:
        try:
            parsed = ReviewerDimensionScore.model_validate(item)
        except ValidationError:
            continue
        scores[parsed.name] = float(parsed.score)
    return scores


def _five_point_model_score(value: Any) -> float | None:
    try:
        raw_score = float(value) * 5
    except (TypeError, ValueError):
        return None
    score = round(raw_score)
    # D24 model scores are exact 1-5 integers after x5 denormalization, so
    # invalid/out-of-contract values are excluded instead of silently clamped.
    if abs(raw_score - score) > 1e-9 or not 1 <= score <= 5:
        return None
    return float(score)


def dimension_mean_absolute_agreement(left: dict[str, float], right: dict[str, float]) -> float | None:
    shared = sorted(set(left) & set(right))
    if not shared:
        return None
    average_delta = sum(abs(left[name] - right[name]) for name in shared) / len(shared)
    # Divide by four because that is the largest gap on the reviewer 1–5 scale.
    return max(0.0, min(1.0, 1 - (average_delta / 4)))


def inter_rater_agreement(rating_artifacts: list[dict[str, Any]]) -> float | None:
    score_maps = [reviewer_dimension_score_map(payload) for payload in rating_artifacts]
    agreements = [
        agreement
        for left, right in combinations(score_maps, 2)
        if (agreement := dimension_mean_absolute_agreement(left, right)) is not None
    ]
    if not agreements:
        return None
    return round(sum(agreements) / len(agreements), 3)


def human_vs_model_agreement(
    rating_artifacts: list[dict[str, Any]],
    normalized_model_scores: dict[str, float],
) -> HumanVsModelAgreement:
    by_dimension: dict[str, list[float]] = {}
    for payload in rating_artifacts:
        for name, score in reviewer_dimension_score_map(payload).items():
            by_dimension.setdefault(name, []).append(score)
    human_medians = {name: float(median(values)) for name, values in by_dimension.items() if values}
    valid_model_scores: dict[str, float] = {}
    excluded_dimensions = 0
    for key, value in normalized_model_scores.items():
        if key not in human_medians:
            continue
        model_score = _five_point_model_score(value)
        if model_score is None:
            excluded_dimensions += 1
            continue
        valid_model_scores[key] = model_score
    compared_dimensions = len(set(human_medians) & set(valid_model_scores))
    agreement = dimension_mean_absolute_agreement(human_medians, valid_model_scores)
    return HumanVsModelAgreement(
        agreement=round(agreement, 3) if agreement is not None else None,
        compared_dimensions=compared_dimensions,
        excluded_dimensions=excluded_dimensions,
    )
