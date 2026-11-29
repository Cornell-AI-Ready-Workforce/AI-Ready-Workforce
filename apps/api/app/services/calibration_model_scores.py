"""Model dimension scores that calibration compares with human ratings (L539: a retired score has none)."""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from app.schemas.score_protocols import is_retired_protocol, stored_scoring_protocol


def _coerce_dimension_score_map(value: Any) -> dict[str, float]:
    if not isinstance(value, dict):
        return {}
    scores: dict[str, float] = {}
    for key, score in value.items():
        try:
            scores[str(key)] = float(score)
        except (TypeError, ValueError):
            continue
    return scores


def model_dimension_scores(payloads: Iterable[Any]) -> dict[str, float] | None:
    """The first score or report payload with dimension scores; None when that stored score is retired."""
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        for score in (payload, payload.get("score_result")):
            if not isinstance(score, dict):
                continue
            scores = _coerce_dimension_score_map(score.get("dimension_scores"))
            if scores:
                return None if is_retired_protocol(stored_scoring_protocol(score)) else scores
    return {}
