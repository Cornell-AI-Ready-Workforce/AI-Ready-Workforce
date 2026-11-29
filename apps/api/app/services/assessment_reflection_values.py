"""Stored reflection answer values and event timestamps."""

from datetime import datetime
from typing import Any

from app.core.assessment_runs_common import _parse_datetime
from app.schemas.contracts import SelfReflectionAnswers


def _event_timestamp(event: dict[str, Any]) -> datetime | None:
    return _parse_datetime(event.get("created_at") or event.get("timestamp"))


def _reflection_answers(payload: dict[str, Any]) -> SelfReflectionAnswers | None:
    if isinstance(payload.get("entries"), list):
        return None
    return SelfReflectionAnswers.model_validate(payload)
