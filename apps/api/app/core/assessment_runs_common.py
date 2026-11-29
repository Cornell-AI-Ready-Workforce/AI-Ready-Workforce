from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger("aiw.assessment_runs")

ASSESSMENT_ATTEMPT_ROLE_SINGLE = "single"
ASSESSMENT_ATTEMPT_ROLE_BASELINE = "baseline_evidence"
ASSESSMENT_ATTEMPT_ROLE_FINAL_MEMO = "final_memo"
ASSESSMENT_LAUNCH_LINK_TTL_DAYS = 14
ASSESSMENT_JOURNEY_TTL_HOURS = 24
ASSESSMENT_AUTOREVOKE_ACTOR_ID = "system:assessment_autorevoke"
ASSESSMENT_AUTOREVOKE_REASON = "autorevoke_24h"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value:
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
    return None


def _datetime_payload_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _timestamp_payload_value(value: datetime | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    parsed = _parse_datetime(value)
    return parsed.isoformat() if parsed is not None else str(value)
