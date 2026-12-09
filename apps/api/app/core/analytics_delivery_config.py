from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from urllib.parse import urlsplit

from app.core.runtime_mode import RuntimeModeConfigError, is_production, parse_runtime_env


class AnalyticsDeliveryConfigError(ValueError):
    """Raised when analytics delivery is not safely configured."""


@dataclass(frozen=True)
class AnalyticsDeliveryConfig:
    mode: str = "disabled"
    endpoint_url: str | None = None
    bearer_token: str | None = None
    dry_run_path: Path | None = None
    timeout_seconds: float = 10.0
    limit: int = 100
    lease_seconds: int = 60
    retry_after_seconds: int = 60
    max_attempts: int = 5

    @classmethod
    def from_env(
        cls,
        environ: Mapping[str, str] | None = None,
    ) -> "AnalyticsDeliveryConfig":
        env = os.environ if environ is None else environ
        try:
            runtime_env = parse_runtime_env(env.get("AIW_RUNTIME_ENV"))
        except RuntimeModeConfigError as exc:
            raise AnalyticsDeliveryConfigError(str(exc)) from exc
        mode = env.get("AIW_ANALYTICS_DELIVERY_MODE", "disabled").strip().lower()
        dry_run_path = env.get("AIW_ANALYTICS_DELIVERY_DRY_RUN_PATH", "").strip()
        config = cls(
            mode=mode,
            endpoint_url=_optional_env(env, "AIW_ANALYTICS_DELIVERY_URL"),
            bearer_token=_optional_env(env, "AIW_ANALYTICS_DELIVERY_BEARER_TOKEN"),
            dry_run_path=Path(dry_run_path) if dry_run_path else Path("outputs/analytics-delivery-dry-run.jsonl"),
            timeout_seconds=_float_env(env, "AIW_ANALYTICS_DELIVERY_TIMEOUT_SECONDS", 10.0),
            limit=_int_env(env, "AIW_ANALYTICS_DELIVERY_BATCH_LIMIT", 100),
            lease_seconds=_int_env(env, "AIW_ANALYTICS_DELIVERY_LEASE_SECONDS", 60),
            retry_after_seconds=_int_env(env, "AIW_ANALYTICS_DELIVERY_RETRY_AFTER_SECONDS", 60),
            max_attempts=_int_env(env, "AIW_ANALYTICS_DELIVERY_MAX_ATTEMPTS", 5),
        )
        config.validate(production_mode=is_production(runtime_env))
        return config

    def validate(self, *, production_mode: bool = False) -> None:
        if self.mode not in {"disabled", "dry_run", "http"}:
            raise AnalyticsDeliveryConfigError(
                "AIW_ANALYTICS_DELIVERY_MODE must be disabled, dry_run, or http"
            )
        if production_mode and self.mode != "http":
            raise AnalyticsDeliveryConfigError(
                "AIW_ANALYTICS_DELIVERY_MODE=http must be set when AIW_RUNTIME_ENV=production"
            )
        if self.mode == "http":
            if not self.endpoint_url:
                raise AnalyticsDeliveryConfigError(
                    "AIW_ANALYTICS_DELIVERY_URL must be set when AIW_ANALYTICS_DELIVERY_MODE=http"
                )
            _validate_http_url(self.endpoint_url, production_mode=production_mode)
            if production_mode and not self.bearer_token:
                raise AnalyticsDeliveryConfigError(
                    "AIW_ANALYTICS_DELIVERY_BEARER_TOKEN must be set when AIW_RUNTIME_ENV=production"
                )
        if self.mode == "dry_run" and self.dry_run_path is None:
            raise AnalyticsDeliveryConfigError(
                "AIW_ANALYTICS_DELIVERY_DRY_RUN_PATH must be set for dry_run delivery"
            )
        if self.limit <= 0:
            raise AnalyticsDeliveryConfigError("AIW_ANALYTICS_DELIVERY_BATCH_LIMIT must be positive")
        if self.lease_seconds <= 0:
            raise AnalyticsDeliveryConfigError("AIW_ANALYTICS_DELIVERY_LEASE_SECONDS must be positive")
        if self.retry_after_seconds <= 0:
            raise AnalyticsDeliveryConfigError(
                "AIW_ANALYTICS_DELIVERY_RETRY_AFTER_SECONDS must be positive"
            )
        if self.max_attempts <= 0:
            raise AnalyticsDeliveryConfigError("AIW_ANALYTICS_DELIVERY_MAX_ATTEMPTS must be positive")


def _optional_env(env: Mapping[str, str], key: str) -> str | None:
    value = env.get(key, "").strip()
    return value or None


def _int_env(env: Mapping[str, str], key: str, default: int) -> int:
    value = env.get(key, "").strip()
    return int(value) if value else default


def _float_env(env: Mapping[str, str], key: str, default: float) -> float:
    value = env.get(key, "").strip()
    return float(value) if value else default


def _validate_http_url(value: str, *, production_mode: bool) -> None:
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise AnalyticsDeliveryConfigError("AIW_ANALYTICS_DELIVERY_URL must be an http(s) URL")
    if parsed.scheme == "https":
        return
    if production_mode:
        raise AnalyticsDeliveryConfigError(
            "AIW_ANALYTICS_DELIVERY_URL must be https when AIW_RUNTIME_ENV=production"
        )
    if parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise AnalyticsDeliveryConfigError(
            "AIW_ANALYTICS_DELIVERY_URL must be https unless it targets local development"
        )
