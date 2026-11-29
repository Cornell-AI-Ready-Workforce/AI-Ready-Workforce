from __future__ import annotations

import argparse
import sys

from app.core.analytics_delivery_config import (
    AnalyticsDeliveryConfig,
    AnalyticsDeliveryConfigError,
)
from app.services.analytics_delivery import (
    ship_due_delivery_events,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ship pseudonymous analytics delivery events to the configured destination."
    )
    parser.add_argument(
        "--check-config",
        action="store_true",
        help="Validate AIW_ANALYTICS_DELIVERY_* configuration without claiming events.",
    )
    parser.add_argument(
        "--require-enabled",
        action="store_true",
        help="Fail config validation when AIW_ANALYTICS_DELIVERY_MODE is disabled.",
    )
    parser.add_argument("--lock-id", default=None)
    parser.add_argument("--limit", type=int, default=None)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        config = AnalyticsDeliveryConfig.from_env()
        if args.limit is not None:
            config = AnalyticsDeliveryConfig(
                mode=config.mode,
                endpoint_url=config.endpoint_url,
                bearer_token=config.bearer_token,
                dry_run_path=config.dry_run_path,
                timeout_seconds=config.timeout_seconds,
                limit=args.limit,
                lease_seconds=config.lease_seconds,
                retry_after_seconds=config.retry_after_seconds,
                max_attempts=config.max_attempts,
            )
            config.validate()
    except AnalyticsDeliveryConfigError as exc:
        print(f"analytics-delivery: FAIL ({exc})", file=sys.stderr)
        return 1

    if args.check_config:
        if args.require_enabled and config.mode == "disabled":
            print(
                "analytics-delivery: FAIL (AIW_ANALYTICS_DELIVERY_MODE must be dry_run or http)",
                file=sys.stderr,
            )
            return 1
        print("analytics-delivery: OK")
        return 0

    try:
        result = ship_due_delivery_events(config, lock_id=args.lock_id)
    except AnalyticsDeliveryConfigError as exc:
        print(f"analytics-delivery: FAIL ({exc})", file=sys.stderr)
        return 1

    print(
        "analytics-delivery: "
        f"claimed={result.claimed} delivered={result.delivered} failed={result.failed} "
        f"retried={result.retried} dead_lettered={result.dead_lettered}"
    )
    return 0 if result.failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
