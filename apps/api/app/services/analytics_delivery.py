"""Delivery worker for pseudonymous analytics outbox rows."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from app.core.analytics_delivery_config import AnalyticsDeliveryConfig, AnalyticsDeliveryConfigError

if TYPE_CHECKING:
    from app.db.analytics_outbox import AnalyticsDeliveryEvent


class AnalyticsDeliveryError(RuntimeError):
    """Raised when a configured analytics destination rejects delivery."""


@dataclass(frozen=True)
class AnalyticsDeliveryResult:
    claimed: int = 0
    delivered: int = 0
    failed: int = 0
    retried: int = 0
    dead_lettered: int = 0


AnalyticsSender = Callable[[AnalyticsDeliveryConfig, "AnalyticsDeliveryEvent"], None]


def ship_due_delivery_events(
    config: AnalyticsDeliveryConfig | None = None,
    *,
    sender: AnalyticsSender | None = None,
    now: datetime | None = None,
    lock_id: str | None = None,
) -> AnalyticsDeliveryResult:
    from app.db import analytics_outbox

    delivery_config = config or AnalyticsDeliveryConfig.from_env()
    delivery_config.validate()
    if delivery_config.mode == "disabled":
        raise AnalyticsDeliveryConfigError(
            "AIW_ANALYTICS_DELIVERY_MODE is disabled; set dry_run or http before shipping"
        )
    deliver = sender or _send_event
    events = analytics_outbox.claim_due_delivery_events(
        now=now,
        limit=delivery_config.limit,
        lease_seconds=delivery_config.lease_seconds,
        lock_id=lock_id,
    )
    delivered = 0
    failed = 0
    retried = 0
    dead_lettered = 0

    for event in events:
        try:
            deliver(delivery_config, event)
        except Exception as exc:  # Convert destination failures into retry state.
            from app.services.job_errors import job_error_detail

            failed += 1
            marked = analytics_outbox.mark_delivery_failed(
                event.id,
                error=job_error_detail(exc),
                now=now,
                retry_after_seconds=delivery_config.retry_after_seconds,
                max_attempts=delivery_config.max_attempts,
            )
            if marked.status == "failed":
                dead_lettered += 1
            else:
                retried += 1
        else:
            analytics_outbox.mark_delivery_delivered(event.id, now=now)
            delivered += 1

    return AnalyticsDeliveryResult(
        claimed=len(events),
        delivered=delivered,
        failed=failed,
        retried=retried,
        dead_lettered=dead_lettered,
    )


def _send_event(config: AnalyticsDeliveryConfig, event: AnalyticsDeliveryEvent) -> None:
    if config.mode == "dry_run":
        _send_dry_run(config, event)
        return
    if config.mode == "http":
        _send_http(config, event)
        return
    raise AnalyticsDeliveryConfigError(
        "AIW_ANALYTICS_DELIVERY_MODE is disabled; set dry_run or http before shipping"
    )


def _send_dry_run(config: AnalyticsDeliveryConfig, event: AnalyticsDeliveryEvent) -> None:
    if config.dry_run_path is None:
        raise AnalyticsDeliveryConfigError(
            "AIW_ANALYTICS_DELIVERY_DRY_RUN_PATH must be set for dry_run delivery"
        )
    config.dry_run_path.parent.mkdir(parents=True, exist_ok=True)
    with config.dry_run_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(_event_envelope(event), default=_json_default, sort_keys=True))
        handle.write("\n")


def _send_http(config: AnalyticsDeliveryConfig, event: AnalyticsDeliveryEvent) -> None:
    if not config.endpoint_url:
        raise AnalyticsDeliveryConfigError(
            "AIW_ANALYTICS_DELIVERY_URL must be set when AIW_ANALYTICS_DELIVERY_MODE=http"
        )
    body = json.dumps(_event_envelope(event), default=_json_default, sort_keys=True).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if config.bearer_token:
        headers["Authorization"] = f"Bearer {config.bearer_token}"
    request = Request(config.endpoint_url, data=body, headers=headers, method="POST")
    try:
        with urlopen(request, timeout=config.timeout_seconds) as response:
            status = getattr(response, "status", 200)
            if status < 200 or status >= 300:
                raise AnalyticsDeliveryError(f"analytics destination returned HTTP {status}")
    except HTTPError as exc:
        error = AnalyticsDeliveryError(f"analytics destination returned HTTP {exc.code}")
        error.provider_status = exc.code
        raise error from exc
    except URLError as exc:
        raise AnalyticsDeliveryError(f"analytics destination unavailable: {exc.reason}") from exc


def _event_envelope(event: AnalyticsDeliveryEvent) -> dict[str, object]:
    return {
        "id": event.id,
        "event_type": event.event_type,
        "source_table": event.source_table,
        "source_id": event.source_id,
        "attempt": event.attempts,
        "payload": event.payload,
        "created_at": event.created_at,
    }


def _json_default(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")
