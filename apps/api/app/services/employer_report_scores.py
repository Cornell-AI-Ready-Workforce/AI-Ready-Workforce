"""Score columns of employer list rows: display statistics and the retired score status (L539)."""
from __future__ import annotations

from typing import Any

from app.schemas.employer_report_stats import EmployerReportsHistogramBucket
from app.schemas.score_protocols import SCORING_PROTOCOL_RETIRED
from app.schemas.staff_reads import ServingReportSummary
from app.services.cohort_report import display_dimension_score


def median_float(values: list[float]) -> float | None:
    if not values:
        return None
    sorted_values = sorted(values)
    midpoint = len(sorted_values) // 2
    if len(sorted_values) % 2 == 1:
        return round(sorted_values[midpoint], 2)
    return round((sorted_values[midpoint - 1] + sorted_values[midpoint]) / 2, 2)


def display_score_stat(value: float | None) -> int | None:
    return display_dimension_score(value) if value is not None else None


# The statistics of a case that has no sessions.
EMPTY_CASE_STATISTICS = {"candidate_count": 0, "median_score_out_of_5": None, "retired_score_excluded_count": 0}


def case_statistics(count: int, lower: float | None, upper: float | None, retired: int) -> dict[str, Any]:
    """Case list and detail fields. A retired score counts apart, out of the median (L541)."""
    median = median_float([lower, upper]) if lower is not None and upper is not None else None
    return {"candidate_count": count, "median_score_out_of_5": display_score_stat(median), "retired_score_excluded_count": retired}


def percentile(values: list[float], percentile: int) -> float | None:
    if not values:
        return None
    sorted_values = sorted(values)
    index = min(len(sorted_values) - 1, int((percentile / 100) * len(sorted_values)))
    return sorted_values[index]


def histogram(values: list[int]) -> list[EmployerReportsHistogramBucket]:
    buckets = [
        EmployerReportsHistogramBucket(score_out_of_5=score, count=0)
        for score in range(0, 6)
    ]
    for value in values:
        buckets[value].count += 1
    return buckets


def score_status(report: ServingReportSummary | None) -> str | None:
    """A row whose served score is retired keeps its other columns, has no score and carries this code."""
    return SCORING_PROTOCOL_RETIRED if report is not None and report.score_result.retired else None


def flag_count(report: ServingReportSummary | None) -> int:
    # A retired row holds no trigger codes; its score_status names the reason.
    return len(report.score_result.trigger_codes or ()) if report is not None else 0
