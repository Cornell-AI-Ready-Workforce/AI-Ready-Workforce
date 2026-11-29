"""The cohort report schema refuses band counts that break the cohort guarantee.

These tests moved from test_cohort_report.py, which may not grow (file_size_baseline.json).
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.contracts import CohortFunnel, CohortGroupBreakdown, CohortReportResponse


def test_band_total_schema_rejects_a_subtractable_complement() -> None:
    reported = CohortGroupBreakdown(
        key="Operations",
        suppressed=False,
        scored_participant_count=5,
        dimension_averages={"deliver": 3},
        dimension_distributions={
            "deliver": {"score_0": 0, "score_1": 0, "score_2": 0, "score_3": 5, "score_4": 0, "score_5": 0}
        },
        dimension_spreads={"deliver": {"min": 3, "max": 3}},
        dimension_scored_counts={"deliver": 5},
        deliverable_quality_bands={"strong": 0, "developing": 5, "focus": 0, "not_yet_observed": 0},
    )
    with pytest.raises(ValidationError, match="complement"):
        CohortReportResponse(
            funnel=CohortFunnel(invited=6, started=6, submitted=6, scored=6),
            retired_score_excluded_count=0,
            by_unit=[reported, CohortGroupBreakdown(key="Finance", suppressed=True)],
            deliverable_quality_bands={"strong": 0, "developing": 5, "focus": 1, "not_yet_observed": 0},
        )


def test_band_counts_must_cover_every_scored_person() -> None:
    with pytest.raises(ValidationError, match="band counts must match"):
        CohortReportResponse(
            funnel=CohortFunnel(invited=5, started=5, submitted=5, scored=5),
            retired_score_excluded_count=0,
            deliverable_quality_bands={
                "strong": 1,
                "developing": 1,
                "focus": 1,
                "not_yet_observed": 1,
            },
        )
    with pytest.raises(ValidationError, match="band counts must match"):
        CohortReportResponse(
            funnel=CohortFunnel(invited=4, started=4, submitted=4, scored=4),
            retired_score_excluded_count=0,
            deliverable_quality_bands={
                "strong": 4,
                "developing": 0,
                "focus": 0,
                "not_yet_observed": 0,
            },
        )
