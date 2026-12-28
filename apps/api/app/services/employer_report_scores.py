"""Score columns of employer list rows: the retired score status (L539) and the flag count."""
from __future__ import annotations

from app.schemas.score_protocols import SCORING_PROTOCOL_RETIRED
from app.schemas.staff_reads import ServingReportSummary


def score_status(report: ServingReportSummary | None) -> str | None:
    """A row whose served score is retired keeps its other columns, has no score and carries this code."""
    return SCORING_PROTOCOL_RETIRED if report is not None and report.score_result.retired else None


def flag_count(report: ServingReportSummary | None) -> int:
    # A retired row holds no trigger codes; its score_status names the reason.
    return len(report.score_result.trigger_codes or ()) if report is not None else 0
