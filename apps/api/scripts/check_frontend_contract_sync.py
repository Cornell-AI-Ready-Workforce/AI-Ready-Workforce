from __future__ import annotations

import sys
import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
OPENAPI_PATH = REPO_ROOT / "contracts/api/openapi.yaml"
FRONTEND_TYPES_PATH = REPO_ROOT / "apps/app/lib/aiw/types.ts"

REQUIRED_SESSION_MODES = [
    "practice",
    "assessment",
    "assessment_no_ai",
    "assessment_ai_assisted",
]


REQUIRED_OPENAPI_PATHS = [
    "/v1/auth/session",
    "/v1/dev/organizations",
    "/v1/dev/bootstrap-org",
    "/v1/dev/login-as",
    "/v1/team/members",
    "/v1/team/members/{membership_id}",
    "/v1/team/invites",
    "/v1/team/invites/accept",
    "/v1/team/invites/{invite_id}/revoke",
    "/v1/assessment-runs/{run_id}/send-invites",
    "/v1/generator-conversations",
    "/v1/generator-conversations/{conversation_id}",
    "/v1/generator-conversations/{conversation_id}/turns",
    "/v1/generator-conversations/{conversation_id}/summarize",
    "/v1/submissions/{session_id}",
    "/v1/submissions/{session_id}/reviews",
    "/v1/calibration/cohorts/{cohort_id}",
    "/v1/employer/cohorts",
    "/v1/employer/reviewers/{reviewer_id}",
    "/v1/employer/anchors/{anchor_id}",
    "/v1/source-packs",
    "/v1/evidence-packets",
]


def _read(path: Path) -> str:
    if not path.exists():
        raise RuntimeError(f"frontend-contract-sync: missing file at {path}")
    return path.read_text(encoding="utf-8")


def _openapi_version() -> str:
    payload = yaml.safe_load(_read(OPENAPI_PATH))
    version = str(payload.get("info", {}).get("version", "")).strip()
    if not version:
        raise RuntimeError("frontend-contract-sync: OpenAPI info.version is missing")
    return version


def _load_openapi() -> dict:
    payload = yaml.safe_load(_read(OPENAPI_PATH))
    if not isinstance(payload, dict):
        raise RuntimeError("frontend-contract-sync: OpenAPI doc did not parse as an object")
    return payload


def _session_mode_enum(openapi_payload: dict) -> list[str]:
    schemas = openapi_payload.get("components", {}).get("schemas", {})
    mode_schema = schemas.get("SessionModeRequest", {}).get("properties", {}).get("mode", {})
    enum_values = mode_schema.get("enum")
    if not isinstance(enum_values, list) or not enum_values:
        raise RuntimeError("frontend-contract-sync: SessionModeRequest.mode enum missing in OpenAPI")
    return [str(item) for item in enum_values]


def _assert_events_get_present(openapi_payload: dict) -> None:
    events_path = openapi_payload.get("paths", {}).get("/v1/sessions/{session_id}/events", {})
    if "get" not in events_path:
        raise RuntimeError("frontend-contract-sync: missing GET /v1/sessions/{session_id}/events in OpenAPI")


def _assert_required_openapi_paths(openapi_payload: dict) -> None:
    paths = openapi_payload.get("paths", {})
    missing = [path for path in REQUIRED_OPENAPI_PATHS if path not in paths]
    if missing:
        raise RuntimeError(f"frontend-contract-sync: OpenAPI missing required paths {missing}")


def _assert_frontend_mode_union() -> None:
    frontend_types = _read(FRONTEND_TYPES_PATH)
    match = re.search(r"export type SessionMode = (?P<body>.+)", frontend_types)
    if match is None:
        raise RuntimeError("frontend-contract-sync: missing `export type SessionMode = ...` in frontend types")
    union_body = match.group("body")
    for mode in REQUIRED_SESSION_MODES:
        if f"\"{mode}\"" not in union_body:
            raise RuntimeError(f"frontend-contract-sync: frontend SessionMode missing `{mode}`")


def main() -> int:
    openapi_payload = _load_openapi()
    version = _openapi_version()

    mode_enum = _session_mode_enum(openapi_payload)
    if sorted(mode_enum) != sorted(REQUIRED_SESSION_MODES):
        raise RuntimeError(
            "frontend-contract-sync: SessionModeRequest enum mismatch "
            f"(expected={REQUIRED_SESSION_MODES}, got={mode_enum})"
        )
    _assert_events_get_present(openapi_payload)
    _assert_required_openapi_paths(openapi_payload)
    _assert_frontend_mode_union()

    print(f"frontend-contract-sync: OK (version={version})")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"frontend-contract-sync: FAIL ({exc})", file=sys.stderr)
        raise SystemExit(1)
