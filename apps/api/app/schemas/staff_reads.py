"""Serving score summaries read from typed score columns, without report payloads."""
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from app.schemas.score_protocols import is_retired_protocol


class ServingScoreSummary(BaseModel):
    """A retired row (L539) keeps its id and scored_at and holds no score fields."""

    id: UUID
    scoring_protocol: str
    overall_score: float | None
    scored_at: datetime
    needs_human_review: bool | None
    trigger_codes: list[str] | None

    @property
    def retired(self) -> bool:
        return is_retired_protocol(self.scoring_protocol)


class ServingReportSummary(BaseModel):
    score_result: ServingScoreSummary
