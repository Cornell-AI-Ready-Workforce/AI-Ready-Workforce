from __future__ import annotations

import argparse
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import requests


STAFF_TOKEN_ENV = "AIW_SMOKE_STAFF_TOKEN"


class RemoteGateAuthError(RuntimeError):
    """Raised when remote-gate authentication is ambiguous or unsafe."""


@dataclass(frozen=True)
class RemoteGateAuth:
    mode: Literal["bootstrap", "deployed-staff"]
    staff_token: str | None = field(repr=False)

    def __repr__(self) -> str:
        token_state = "<redacted>" if self.staff_token is not None else "None"
        return f"RemoteGateAuth(mode={self.mode!r}, staff_token={token_state})"


def bootstrap_user_id(tenant_id: str, role: str, *, default: str) -> str:
    # Demo cleanup permits only the seeded staff accounts.
    if tenant_id == "org_aiw-demo":
        return f"aiw_demo_{role}"
    return default


def add_remote_gate_auth_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--staff-token",
        default=None,
        help="Operator-supplied deployed admin token; prefer a file or environment variable.",
    )
    parser.add_argument(
        "--staff-token-file",
        "--token-file",
        dest="staff_token_file",
        type=Path,
        default=None,
        help=f"Read the deployed admin token from a file instead of {STAFF_TOKEN_ENV}.",
    )


def resolve_remote_gate_auth(
    args: argparse.Namespace,
    *,
    environ: Mapping[str, str] | None = None,
) -> RemoteGateAuth:
    environment = os.environ if environ is None else environ
    sources: list[tuple[str, str | Path]] = []
    if args.staff_token is not None:
        sources.append(("--staff-token", str(args.staff_token)))
    if args.staff_token_file is not None:
        sources.append(("--staff-token-file", args.staff_token_file))
    if STAFF_TOKEN_ENV in environment:
        sources.append((STAFF_TOKEN_ENV, environment[STAFF_TOKEN_ENV]))

    if len(sources) > 1:
        names = ", ".join(source for source, _value in sources)
        raise RemoteGateAuthError(
            f"multiple deployed staff token sources configured: {names}"
        )
    if not sources:
        return RemoteGateAuth(mode="bootstrap", staff_token=None)

    source, raw_value = sources[0]
    if isinstance(raw_value, Path):
        try:
            raw_token = raw_value.read_text(encoding="utf-8")
        except OSError as exc:
            raise RemoteGateAuthError(
                f"unable to read deployed staff token file: {raw_value}"
            ) from exc
    else:
        raw_token = raw_value

    token = raw_token.strip()
    if not token:
        raise RemoteGateAuthError(f"deployed staff token from {source} must not be empty")
    if any(character.isspace() for character in token):
        raise RemoteGateAuthError(
            f"deployed staff token from {source} must not contain whitespace"
        )
    return RemoteGateAuth(mode="deployed-staff", staff_token=token)


def validate_deployed_staff_session(
    *,
    base_url: str,
    token: str,
    tenant_id: str,
    request_get: Callable[..., Any] = requests.get,
) -> dict[str, Any]:
    response = request_get(
        f"{base_url.rstrip('/')}/v1/auth/session",
        headers={"Authorization": f"Bearer {token}"},
        timeout=10,
    )
    if response.status_code != 200:
        raise RemoteGateAuthError(
            "deployed staff token session preflight failed: "
            f"status={response.status_code} expected=200"
        )
    payload = response.json()
    if not isinstance(payload, dict):
        raise RemoteGateAuthError(
            "deployed staff token session preflight returned a non-object response"
        )
    actual_tenant = str(payload.get("organization_id", ""))
    if actual_tenant != tenant_id:
        raise RemoteGateAuthError(
            "deployed staff token tenant mismatch: "
            f"expected={tenant_id} actual={actual_tenant or '<missing>'}"
        )
    role = str(payload.get("role", ""))
    if role != "admin":
        raise RemoteGateAuthError(
            "deployed staff token admin role required: "
            f"actual={role or '<missing>'}"
        )
    return payload
