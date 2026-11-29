#!/usr/bin/env python
from __future__ import annotations

import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[3]
API_DIR = ROOT_DIR / "apps" / "api"

if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from app.providers.model_catalog import (
    GEMINI_4_ARGON_ROUTE,
    GEMINI_4_HYDROGEN_ROUTE,
    CatalogSnapshot,
    fetch_model_catalog,
)


def load_local_runtime_env() -> Path | None:
    for path in (API_DIR / ".env.local", API_DIR / ".env"):
        if not path.exists():
            continue
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if not key:
                continue
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                value = value[1:-1]
            os.environ.setdefault(key, value)
        return path
    return None


@dataclass(frozen=True)
class ManagedProviderStatus:
    ok: bool
    reason: str
    required_model_count: int = 0
    available_model_count: int = 0


def _env(name: str) -> str:
    return os.getenv(name, "").strip()


def validate_managed_provider(
    *,
    fetch_catalog: Callable[..., CatalogSnapshot] = fetch_model_catalog,
) -> ManagedProviderStatus:
    provider = (_env("AIW_MODEL_PROVIDER") or "litellm").lower()
    if provider != "litellm":
        return ManagedProviderStatus(False, "model_provider_not_managed")

    base_url = _env("AIW_LITELLM_BASE_URL")
    api_key = _env("AIW_LITELLM_API_KEY")
    if not base_url:
        return ManagedProviderStatus(False, "litellm_base_url_missing")
    if not api_key:
        return ManagedProviderStatus(False, "litellm_api_key_missing")

    try:
        catalog = fetch_catalog(base_url=base_url, api_key=api_key)
    except RuntimeError as exc:
        return ManagedProviderStatus(False, str(exc))

    for route in (GEMINI_4_HYDROGEN_ROUTE, GEMINI_4_ARGON_ROUTE):
        if route not in catalog.available_models:
            return ManagedProviderStatus(False, f"provider_litellm_required_route_missing:{route}")

    return ManagedProviderStatus(
        True,
        "managed_provider_ready",
        required_model_count=len(catalog.required_models),
        available_model_count=len(catalog.available_models),
    )


def main() -> int:
    load_local_runtime_env()
    status = validate_managed_provider()
    if not status.ok:
        print(f"managed-provider: FAIL reason={status.reason}", file=sys.stderr)
        return 1
    print(
        "managed-provider: OK "
        f"required_models={status.required_model_count} "
        f"available_models={status.available_model_count}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
