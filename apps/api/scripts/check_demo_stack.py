#!/usr/bin/env python
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable

import requests

ROOT_DIR = Path(__file__).resolve().parents[3]
API_DIR = ROOT_DIR / "apps" / "api"
APP_DIR = ROOT_DIR / "apps" / "app"
LINK_UNAVAILABLE_PAGE_MARKER = 'data-page="link-unavailable"'

if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from app.providers.model_catalog import MODEL_CAPABILITIES


def _require_json(response: requests.Response, *, step: str, expected_status: int) -> dict[str, Any]:
    if response.status_code != expected_status:
        raise RuntimeError(
            f"{step} failed: status={response.status_code} expected={expected_status} body={response.text[:500]}"
        )
    payload = response.json()
    if not isinstance(payload, dict):
        raise RuntimeError(f"{step} failed: expected JSON object response")
    return payload


def _require_status(
    response: requests.Response,
    *,
    step: str,
    expected_statuses: set[int],
) -> None:
    if response.status_code not in expected_statuses:
        raise RuntimeError(
            f"{step} failed: status={response.status_code} expected={sorted(expected_statuses)} body={response.text[:500]}"
        )


def _issue_token(
    *,
    base_url: str,
    bootstrap_token: str,
    role: str,
    tenant_id: str,
    user_id: str,
) -> str:
    payload = _require_json(
        requests.post(
            f"{base_url}/v1/auth/token",
            headers={"X-Bootstrap-Token": bootstrap_token},
            json={"role": role, "user_id": user_id, "tenant_id": tenant_id, "expires_in_seconds": 1800},
            timeout=10,
        ),
        step=f"issue_token_{role}",
        expected_status=201,
    )
    return str(payload["access_token"])


def _assert_worker_ready(base_url: str, token: str) -> None:
    payload = _require_json(
        requests.get(f"{base_url}/v1/workers/health", headers={"Authorization": f"Bearer {token}"}, timeout=10),
        step="worker_health",
        expected_status=200,
    )
    if payload.get("overall_status") != "ok":
        raise RuntimeError(f"worker health is not ready: {payload}")
    workers = payload.get("workers")
    if not isinstance(workers, list) or not any(isinstance(worker, dict) and worker.get("status") == "ok" for worker in workers):
        raise RuntimeError(f"worker health has no ready worker heartbeat: {payload}")


def _assert_provider_certificate_config() -> None:
    provider = os.getenv("AIW_MODEL_PROVIDER", "litellm").strip().lower()
    if provider != "litellm":
        return
    ssl_cert_file = os.getenv("SSL_CERT_FILE", "").strip()
    requests_ca_bundle = os.getenv("REQUESTS_CA_BUNDLE", "").strip()
    if not ssl_cert_file or not Path(ssl_cert_file).exists():
        raise RuntimeError("provider certificate check failed: SSL_CERT_FILE is missing or not readable")
    if not requests_ca_bundle or not Path(requests_ca_bundle).exists():
        raise RuntimeError("provider certificate check failed: REQUESTS_CA_BUNDLE is missing or not readable")


def _assert_model_options(base_url: str) -> dict[str, Any]:
    _assert_provider_certificate_config()
    return _require_json(
        requests.get(f"{base_url}/v1/meta/model-options", timeout=15),
        step="model_options_provider_certificate_check",
        expected_status=200,
    )


def _litellm_completion(**kwargs):
    from litellm import completion

    return completion(**kwargs)


def _assert_codesign_completion_preflight(
    model_options: dict[str, Any],
    *,
    completion_fn: Callable[..., Any] = _litellm_completion,
) -> None:
    provider = os.getenv("AIW_MODEL_PROVIDER", "litellm").strip().lower()
    if provider != "litellm":
        return

    defaults = model_options.get("defaults_by_agent")
    codesign_model = defaults.get("codesign") if isinstance(defaults, dict) else None
    options = model_options.get("options")
    resolved_model = None
    if isinstance(codesign_model, str) and isinstance(options, list):
        for option in options:
            if (
                isinstance(option, dict)
                and option.get("model") == codesign_model
                and option.get("available") is True
            ):
                candidate = option.get("resolved_model")
                resolved_model = candidate if isinstance(candidate, str) else codesign_model
                break
    if not resolved_model:
        raise RuntimeError("provider_codesign_model_unavailable")

    base_url = os.getenv("AIW_LITELLM_BASE_URL", "").strip()
    api_key = os.getenv("AIW_LITELLM_API_KEY", "").strip()
    if not base_url:
        raise RuntimeError("provider_litellm_base_url_missing")
    if not api_key:
        raise RuntimeError("provider_litellm_api_key_missing")
    timeout_seconds = max(
        5.0,
        float(os.getenv("AIW_PROVIDER_REQUEST_TIMEOUT_SECONDS", "45")),
    )

    # This is deliberately a single 16-token inference request. Catalog
    # readiness alone does not prove the configured codesign deployment can
    # complete, and a readiness probe must not hide SDK retry multiplication.
    capabilities = MODEL_CAPABILITIES.get(codesign_model)
    if capabilities is None:
        raise RuntimeError("provider_codesign_model_not_allowed")
    completion_kwargs = {
        "model": resolved_model,
        "messages": [{"role": "user", "content": "Reply with OK."}],
        "base_url": base_url,
        "api_key": api_key,
        "timeout": timeout_seconds,
        "max_tokens": 16,
        "max_retries": 0,
        # Match LiteLLMProvider's gateway routing in litellm_provider.py:500.
        "custom_llm_provider": "openai",
    }
    if capabilities.supports_reasoning_effort:
        completion_kwargs["reasoning_effort"] = "high"
    completion_fn(**completion_kwargs)


def _assert_frontend_routes(app_base_url: str) -> None:
    expected_location = "/link-unavailable?reason=not_found"
    candidate_response = requests.get(
        f"{app_base_url}/assessment/start?token=demo-stack-invalid-token",
        allow_redirects=False,
        timeout=15,
    )
    _require_status(
        candidate_response,
        step="candidate_invalid_token_route",
        expected_statuses={307},
    )
    actual_location = candidate_response.headers.get("Location")
    if actual_location != expected_location:
        raise RuntimeError(
            "candidate_invalid_token_route failed: "
            f"Location={actual_location!r} expected={expected_location!r}"
        )
    unavailable_response = requests.get(
        f"{app_base_url}{expected_location}",
        timeout=15,
    )
    _require_status(
        unavailable_response,
        step="candidate_link_unavailable_page",
        expected_statuses={200},
    )
    if LINK_UNAVAILABLE_PAGE_MARKER not in unavailable_response.text:
        raise RuntimeError(
            "candidate_link_unavailable_page failed: "
            f"marker={LINK_UNAVAILABLE_PAGE_MARKER!r} missing"
        )
    _require_status(
        requests.get(
            f"{app_base_url}/operator",
            allow_redirects=False,
            timeout=15,
        ),
        step="operator_route",
        expected_statuses={200, 302, 303, 307, 308},
    )


def _assert_dev_manifest(frontend_mode: str, next_dist_dir: str) -> None:
    if frontend_mode.strip().lower() != "dev":
        return
    manifest_path = APP_DIR / next_dist_dir / "dev" / "server" / "app-paths-manifest.json"
    if not manifest_path.exists():
        raise RuntimeError(f"dev frontend app-paths-manifest.json is missing: {manifest_path}")
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    route_keys = sorted(str(key) for key in payload.keys())
    meaningful_routes = [key for key in route_keys if key not in {"/_not-found/page", "/_not-found"}]
    if not meaningful_routes:
        raise RuntimeError(
            "dev frontend route manifest only contains _not-found; restart with production demo stack or rebuild dev routes"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Check the local assessment stack before running smoke gates.")
    parser.add_argument("--api-base-url", default=os.environ.get("AIW_API_BASE_URL", "http://127.0.0.1:8881"))
    parser.add_argument("--app-base-url", default=os.environ.get("AIW_APP_BASE_URL", "http://127.0.0.1:3024"))
    parser.add_argument("--bootstrap-token", default=os.environ.get("AIW_BOOTSTRAP_TOKEN", "aiw-bootstrap-dev"))
    parser.add_argument("--tenant-id", default=os.environ.get("AIW_DEV_ORGANIZATION_ID", "org_aiw-demo"))
    parser.add_argument("--admin-user-id", default=os.environ.get("AIW_DEV_ADMIN_USER_ID", "aiw_demo_admin"))
    parser.add_argument("--frontend-mode", default=os.environ.get("FRONTEND_MODE", "production"))
    parser.add_argument("--next-dist-dir", default=os.environ.get("AIW_NEXT_DIST_DIR", ".next"))
    parser.add_argument(
        "--expected-command",
        default="FRONTEND_MODE=production AIW_MODEL_PROVIDER=smoke make demo-stack",
    )
    args = parser.parse_args()

    api_base_url = args.api_base_url.rstrip("/")
    app_base_url = args.app_base_url.rstrip("/")

    try:
        _require_json(requests.get(f"{api_base_url}/health", timeout=10), step="api_health", expected_status=200)
        admin_token = _issue_token(
            base_url=api_base_url,
            bootstrap_token=args.bootstrap_token,
            role="admin",
            tenant_id=args.tenant_id,
            user_id=args.admin_user_id,
        )
        _assert_worker_ready(api_base_url, admin_token)
        model_options = _assert_model_options(api_base_url)
        _assert_codesign_completion_preflight(model_options)
        _assert_frontend_routes(app_base_url)
        _assert_dev_manifest(args.frontend_mode, args.next_dist_dir)
    except Exception as exc:
        print(
            "demo-stack-check: FAIL "
            f"api={api_base_url} app={app_base_url} "
            f"start_command={args.expected_command!r} reason={exc}",
            file=sys.stderr,
        )
        return 1

    print(
        "demo-stack-check: OK api, worker, provider completion, "
        "candidate route, staff route"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
