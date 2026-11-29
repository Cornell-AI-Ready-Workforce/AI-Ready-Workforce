"""The employer reviewer profile.

A contract field ``retired_score_excluded_count`` counts the sessions whose current score is retired: the
dimension bias rows leave them out (L541).
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


ReviewerStatus = Literal["calibrated", "drift", "onboarding", "paused", "suspended"]


ReviewerLevel = Literal["L1", "L2", "L3"]


class EmployerReviewerKpiTile(BaseModel):
    label: str
    value: str
    sub: str | None = None
    tone: Literal["good", "warn", "neutral"] | None = None


class EmployerReviewerDimBiasRow(BaseModel):
    label: str
    delta: str
    delta_numeric: float
    n: int
    note: str


class EmployerReviewerActivityRow(BaseModel):
    ts: str
    verb: str
    obj: str
    meta: str
    tone: Literal["neutral", "warn", "good"]


class EmployerReviewerQueueSummary(BaseModel):
    pending: int
    done_count: int
    done_of: int
    eta_label: str


class EmployerReviewerAssignedCohort(BaseModel):
    id: str
    count_label: str


class EmployerReviewerAnchorCitation(BaseModel):
    id: str
    label: str
    count: int


class EmployerReviewerProfileHeader(BaseModel):
    reviewer_id: str
    badge_id: str
    name: str
    initials: str
    email_local: str
    status: ReviewerStatus
    level: ReviewerLevel
    level_label: str
    meta_line: str


class EmployerReviewerProfileResponse(BaseModel):
    header: EmployerReviewerProfileHeader
    kpis: list[EmployerReviewerKpiTile] = Field(default_factory=list)
    dim_bias: list[EmployerReviewerDimBiasRow] = Field(default_factory=list)
    activity: list[EmployerReviewerActivityRow] = Field(default_factory=list)
    queue: EmployerReviewerQueueSummary
    cohorts: list[EmployerReviewerAssignedCohort] = Field(default_factory=list)
    top_anchors: list[EmployerReviewerAnchorCitation] = Field(default_factory=list)
    retired_score_excluded_count: int = Field(ge=0)
