"""Score statistics of the employer report list.

A contract field ``retired_score_excluded_count`` counts the sessions whose current score is
retired: they stay in the other counts and are left out of the score numbers (L541).
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class EmployerReportsHistogramBucket(BaseModel):
    score_out_of_5: int = Field(ge=0, le=5)
    count: int


class EmployerReportStats(BaseModel):
    total: int
    median_score_out_of_5: int | None = Field(default=None, ge=0, le=5)
    p25_score_out_of_5: int | None = Field(default=None, ge=0, le=5)
    p75_score_out_of_5: int | None = Field(default=None, ge=0, le=5)
    retired_score_excluded_count: int = Field(ge=0)
    awaiting_review: int
    in_review: int
    review_complete: int
