"""Operator score-version import (aiw-score-versions/1): one chunk of lab score versions."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import ErrorResponse
from app.schemas.score_protocols import StepsPins


class ScoreVersionBundle(BaseModel):
    """One chunk of lab score versions: format aiw-score-versions/1, version_label recovery_day_v1 or recovery_day_v3, source lab_import.

    Each sessions entry holds session_id, task, order_rule, dimension_order, packet_sha256,
    entry_sha256 and dimensions.
    """

    model_config = ConfigDict(extra="forbid")

    format: str
    version_label: str
    source: str
    lab_run_id: str = Field(min_length=1)
    pins: StepsPins
    family_ids: list[str] = Field(min_length=1)
    sessions: list[dict[str, Any]] = Field(min_length=1)


ScoreVersionOutcomeName = Literal["new", "unchanged", "conflict", "refused"]


class ScoreVersionOutcome(BaseModel):
    session_id: str
    outcome: ScoreVersionOutcomeName
    # Set for conflict and refused.
    code: str | None = None


class ScoreVersionCounts(BaseModel):
    new: int
    unchanged: int
    conflict: int
    refused: int


class ScoreVersionImportResponse(BaseModel):
    dry_run: bool
    version_label: str
    lab_run_id: str
    counts: ScoreVersionCounts
    sessions: list[ScoreVersionOutcome]


class ScoreVersionImportRefusedResponse(ScoreVersionImportResponse, ErrorResponse):
    """409 score_version_import_refused: a session is refused or conflicts, and nothing was written."""

    error_code: Literal["score_version_import_refused"]
    error_detail: str
    request_id: str
