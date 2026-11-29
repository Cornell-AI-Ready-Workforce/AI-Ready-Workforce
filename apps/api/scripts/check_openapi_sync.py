from __future__ import annotations

import sys
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

API_ROOT = Path(__file__).resolve().parents[1]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app.main import app


REPO_ROOT = Path(__file__).resolve().parents[3]
OPENAPI_PATH = REPO_ROOT / "contracts" / "api" / "openapi.yaml"


def _load_contract_openapi() -> dict:
    if not OPENAPI_PATH.exists():
        raise RuntimeError(f"openapi-sync: missing contract file at {OPENAPI_PATH}")
    payload = yaml.safe_load(OPENAPI_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError("openapi-sync: contracts/api/openapi.yaml did not parse as an object")
    return payload


def _load_runtime_openapi() -> dict:
    with TestClient(app) as client:
        response = client.get("/openapi.json")
    if response.status_code != 200:
        raise RuntimeError(f"openapi-sync: /openapi.json returned status={response.status_code}")
    payload = response.json()
    if not isinstance(payload, dict):
        raise RuntimeError("openapi-sync: runtime openapi.json did not parse as an object")
    return payload


def main() -> int:
    contract_payload = _load_contract_openapi()
    runtime_payload = _load_runtime_openapi()

    if contract_payload == runtime_payload:
        print("openapi-sync: OK")
        return 0

    contract_paths = set((contract_payload.get("paths") or {}).keys())
    runtime_paths = set((runtime_payload.get("paths") or {}).keys())
    missing_in_contract = sorted(runtime_paths - contract_paths)
    stale_in_contract = sorted(contract_paths - runtime_paths)

    print("openapi-sync: contracts/api/openapi.yaml is out of sync with runtime /openapi.json")
    if missing_in_contract:
        print(f"openapi-sync: missing in contract ({len(missing_in_contract)}): {missing_in_contract[:20]}")
    if stale_in_contract:
        print(f"openapi-sync: stale in contract ({len(stale_in_contract)}): {stale_in_contract[:20]}")
    print("openapi-sync: run `uv run python apps/api/scripts/dump_openapi.py` and commit the updated spec")
    return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"openapi-sync: FAIL ({exc})", file=sys.stderr)
        raise SystemExit(1)
