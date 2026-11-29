from __future__ import annotations

import logging
from collections.abc import Callable

from app.core.request_context import get_request_id
from app.db import analytics_outbox


logger = logging.getLogger("aiw.analytics")


def _safe_emit(label: str, emit: Callable[[], None]) -> None:
    try:
        emit()
    except Exception as error:
        logger.error(
            "analytics_outbox_emit_failed",
            extra={
                "analytics_event": label,
                "request_id": get_request_id(),
                "error_type": type(error).__name__,
            },
        )


def emit_ai_call_completed(
    *,
    tenant_id: str | None,
    person_id: str | None,
    agent_type: str,
    resolved_model: str,
    latency_ms: int | None,
) -> None:
    if not tenant_id:
        return
    cohort_person_id = person_id or "system"

    def _emit() -> None:
        analytics_outbox.emit_ai_call_summary(
            tenant_id=tenant_id,
            person_id=cohort_person_id,
            agent_type=agent_type,
            resolved_model=resolved_model,
            latency_ms=latency_ms,
        )

    _safe_emit("ai_call_completed", _emit)
