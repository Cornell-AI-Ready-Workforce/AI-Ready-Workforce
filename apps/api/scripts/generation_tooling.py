from __future__ import annotations

import argparse
import os
import time
from typing import Any

import requests


DEFAULT_BASE_URL = "http://127.0.0.1:8881"
DEFAULT_TENANT_ID = "org_aiw-demo"
DEFAULT_POLL_DEADLINE_SECONDS = 360.0
DEFAULT_MINT_POLL_DEADLINE_SECONDS = 1200.0


class PipelineClient:
    def __init__(self, *, base_url: str, token: str, operator_library: bool = False) -> None:
        self.base_url = base_url.rstrip("/")
        self.operator_library = operator_library
        self.headers = {"Authorization": f"Bearer {token}"}

    def request(
        self,
        method: str,
        path: str,
        *,
        expected_status: int | tuple[int, ...],
        step: str,
        json_payload: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if self.operator_library:
            if not path.startswith('/v1/'):
                raise ValueError('Library authoring requires a /v1/ API path')
            path = '/v1/operator/scenario-library/' + path.removeprefix('/v1/')
        url = f"{self.base_url}{path}"
        try:
            response = requests.request(
                method,
                url,
                headers={**self.headers, **(headers or {})},
                json=json_payload,
                timeout=30,
            )
        except requests.RequestException as exc:
            raise RuntimeError(
                f"{step} failed: request to {url} failed: {exc}"
            ) from exc
        if response.status_code not in (expected_status if isinstance(expected_status, tuple) else (expected_status,)):
            raise RuntimeError(
                f"{step} failed: status={response.status_code} "
                f"expected={expected_status} body={response.text[:1000]}"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeError(
                f"{step} failed: expected JSON response, body={response.text[:1000]}"
            ) from exc
        if not isinstance(payload, dict):
            raise RuntimeError(
                f"{step} failed: expected JSON object, got {type(payload).__name__}"
            )
        return payload

    def get(self, path: str, *, step: str) -> dict[str, Any]:
        return self.request("GET", path, expected_status=200, step=step)

    def post(
        self,
        path: str,
        *,
        expected_status: int | tuple[int, ...],
        step: str,
        json_payload: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            path,
            expected_status=expected_status,
            step=step,
            json_payload=json_payload,
            headers=headers,
        )

    def patch(
        self,
        path: str,
        *,
        step: str,
        json_payload: dict[str, Any],
    ) -> dict[str, Any]:
        return self.request(
            "PATCH",
            path,
            expected_status=200,
            step=step,
            json_payload=json_payload,
        )

    def poll_job(
        self,
        job_id: str,
        *,
        deadline_seconds: float,
        interval_seconds: float,
    ) -> dict[str, Any]:
        if deadline_seconds <= 0:
            raise ValueError("poll deadline must be greater than zero")
        if interval_seconds <= 0:
            raise ValueError("poll interval must be greater than zero")
        deadline = time.monotonic() + deadline_seconds
        last_status: dict[str, Any] | None = None
        while True:
            last_status = self.get(
                f"/v1/jobs/{job_id}",
                step=f"poll job {job_id}",
            )
            status = str(last_status.get("status", ""))
            if status == "completed":
                result = self.get(
                    f"/v1/jobs/{job_id}/result",
                    step=f"read result for job {job_id}",
                )
                if result.get("status") != "completed":
                    raise RuntimeError(
                        f"job {job_id} result was not completed: {result}"
                    )
                return result
            if status.startswith("failed") or status in {
                "cancelled",
                "canceled",
            }:
                raise RuntimeError(
                    f"job {job_id} failed: code={last_status.get('error_code')} "
                    f"detail={last_status.get('error_detail')}"
                )
            remaining_seconds = deadline - time.monotonic()
            if remaining_seconds <= 0:
                break
            time.sleep(min(interval_seconds, remaining_seconds))
        raise RuntimeError(
            f"job {job_id} timed out after {deadline_seconds:.1f}s; "
            f"last_status={last_status}"
        )


def add_connection_arguments(parser: argparse.ArgumentParser, *, allow_operator_library: bool = False) -> None:
    if allow_operator_library:
        parser.add_argument('--operator-token', default=os.getenv('AIW_OPERATOR_TOKEN'),
                            help='Platform operator token for library-scoped authoring; no bootstrap or tenant selection')
    parser.add_argument(
        "--base-url",
        default=os.getenv("AIW_API_BASE_URL", DEFAULT_BASE_URL),
        help="API base URL (default: AIW_API_BASE_URL or %(default)s)",
    )
    parser.add_argument(
        "--token",
        default=os.getenv("AIW_API_TOKEN"),
        help="Existing staff API token (default: AIW_API_TOKEN)",
    )
    parser.add_argument(
        "--bootstrap-token",
        default=os.getenv("AIW_BOOTSTRAP_TOKEN"),
        help="Bootstrap token used to mint a staff token when --token is absent",
    )
    parser.add_argument(
        "--tenant-id",
        default=os.getenv("AIW_DEV_ORGANIZATION_ID", DEFAULT_TENANT_ID),
        help="Organization id for bootstrap authentication",
    )
    parser.add_argument(
        "--user-id",
        default=os.getenv("AIW_GENERATION_OPERATOR_USER_ID", "generation-operator"),
        help="Named operator id recorded by review and approval gates",
    )


def client_from_args(args: argparse.Namespace) -> PipelineClient:
    if getattr(args, 'operator_token', None):
        return PipelineClient(base_url=args.base_url, token=str(args.operator_token), operator_library=True)
    if args.token:
        return PipelineClient(base_url=args.base_url, token=str(args.token))
    if not args.bootstrap_token:
        raise RuntimeError(
            "authentication required: pass --token/AIW_API_TOKEN or "
            "--bootstrap-token/AIW_BOOTSTRAP_TOKEN"
        )
    token = issue_role_token(
        base_url=str(args.base_url),
        bootstrap_token=str(args.bootstrap_token),
        role="admin",
        user_id=str(args.user_id),
        tenant_id=str(args.tenant_id),
    )
    return PipelineClient(base_url=str(args.base_url), token=token)


def issue_role_token(
    *,
    base_url: str,
    bootstrap_token: str,
    role: str,
    user_id: str,
    tenant_id: str,
) -> str:
    url = f"{base_url.rstrip('/')}/v1/auth/token"
    try:
        response = requests.post(
            url,
            headers={"X-Bootstrap-Token": bootstrap_token},
            json={
                "role": role,
                "user_id": user_id,
                "tenant_id": tenant_id,
                "expires_in_seconds": 3600,
            },
            timeout=30,
        )
    except requests.RequestException as exc:
        raise RuntimeError(
            f"issue {role} token failed: request to {url} failed: {exc}"
        ) from exc
    if response.status_code != 201:
        raise RuntimeError(
            f"issue {role} token failed: "
            f"status={response.status_code} expected=201 body={response.text[:1000]}"
        )
    payload = response.json()
    token = payload.get("access_token") if isinstance(payload, dict) else None
    if not isinstance(token, str) or not token:
        raise RuntimeError(f"issue {role} token failed: access_token missing")
    return token
