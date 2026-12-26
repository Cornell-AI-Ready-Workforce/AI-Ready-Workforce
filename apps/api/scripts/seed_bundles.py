"""Import seed folders into the scenario library and assign them to an organization.

A seed's slug and idempotency keys are fixed, so a rerun changes nothing. The
platform operator signs in with the stack's AIW_PLATFORM_OPERATOR_EMAILS and
AIW_PLATFORM_OPERATOR_PASSWORD.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from typing import Any

import httpx

SCRIPT_ROOT = Path(__file__).resolve().parent
API_ROOT = SCRIPT_ROOT.parent
for root in (API_ROOT, SCRIPT_ROOT):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from aiw_ops_lib.core import OpsError
from aiw_ops_lib.scenario_bundles import BASE, read_folder
from scripts.generation_tooling import PipelineClient
from scripts.seed_units import require_folder_unit

# The policy the seeds' runs had before they became library bundles. The assignment sets the arm and
# no oral defense; the seed patches the rest when the assigned run differs.
SEED_POLICY = {"improvement_bonus": True}


def mint_operator_token(base_url: str, email: str, password: str) -> str:
    try:
        with httpx.Client(base_url=base_url, timeout=30) as client:
            response = client.post(
                "/v1/auth/operator-token",
                json={"email": email, "password": password},
            )
    except httpx.RequestError as exc:
        raise RuntimeError(f"API is unreachable at {base_url}: {exc}") from exc
    if response.status_code == 404:
        raise RuntimeError(
            "operator sign-in is disabled on this API: start it with "
            "AIW_PLATFORM_OPERATOR_EMAILS and AIW_PLATFORM_OPERATOR_PASSWORD"
        )
    if response.status_code == 401:
        raise RuntimeError(
            "operator sign-in refused (HTTP 401): check that AIW_PLATFORM_OPERATOR_EMAILS and "
            f"AIW_PLATFORM_OPERATOR_PASSWORD match the stack running at {base_url}"
        )
    if response.status_code != 201:
        raise RuntimeError(f"operator token request failed: HTTP {response.status_code}")
    return str(response.json()["access_token"])


def _default_operator_email() -> str | None:
    raw = os.getenv("AIW_PLATFORM_OPERATOR_EMAILS")
    if not raw:
        return None
    try:
        emails = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(
            'AIW_PLATFORM_OPERATOR_EMAILS must be a JSON list, such as ["ops-qa@cornell.edu"]'
        ) from exc
    if not isinstance(emails, list) or not emails:
        raise ValueError("AIW_PLATFORM_OPERATOR_EMAILS must be a non-empty JSON list")
    return str(emails[0])


def operator_client(base_url: str, email: str | None = None) -> PipelineClient:
    """Sign in as the platform operator; email defaults to the first AIW_PLATFORM_OPERATOR_EMAILS entry."""
    email = email or _default_operator_email()
    password = os.getenv("AIW_PLATFORM_OPERATOR_PASSWORD")
    if not email or not password:
        raise ValueError(
            "seeding needs the stack's operator sign-in: set AIW_PLATFORM_OPERATOR_EMAILS "
            "and AIW_PLATFORM_OPERATOR_PASSWORD"
        )
    return PipelineClient(base_url=base_url, token=mint_operator_token(base_url, email, password))


def import_seed(client: PipelineClient, folder: Path, *, slug: str, name: str | None = None) -> dict[str, Any]:
    """Ensure the library, then import, publish and register the folder under slug for all organizations.

    name replaces the manifest name. The dry run returns the scenario of an earlier import with the same key. A
    folder without scoring/ is refused before any call (require_folder_unit)."""
    try:
        bundle = read_folder(folder)
    except OpsError as exc:
        raise ValueError(f"seed folder {folder}: {exc}") from None
    require_folder_unit(folder, bundle)
    client.post("/v1/operator/scenario-library", expected_status=200, step="ensure the scenario library")
    if name is not None:
        bundle["manifest"]["name"] = name
    body = {"slug": slug, "availability": "all", "bundle": bundle}
    headers = {"Idempotency-Key": f"seed-import-{slug}"}
    imported = client.post(f"{BASE}/import", expected_status=200, step=f"check the {slug} import",
                           json_payload={**body, "dry_run": True}, headers=headers)
    if imported["scenario_id"] is None:
        # 200 is the replay of a concurrent seeder's first import with the same key: the same success.
        imported = client.post(f"{BASE}/import", expected_status=(200, 201), step=f"import {slug}",
                               json_payload=body, headers=headers)
    return imported


def seed_bundle(
    client: PipelineClient,
    manifest: Path,
    organization_id: str,
    *,
    admin: PipelineClient,
    feedback_condition: str = "ai_feedback",
) -> dict[str, Any]:
    """Import the manifest's folder as seed-<folder name>, assign it to the organization and give its run the
    old seed policy; return the assignment. admin is an organization admin: only it can change a run policy."""
    if manifest.name != "manifest.yaml":
        raise ValueError(f"a seed folder holds its manifest as manifest.yaml: {manifest}")
    folder = manifest.parent
    scenario_id = import_seed(client, folder, slug=f"seed-{folder.name}")["scenario_id"]
    arm = {"condition_assignment": "fixed", "feedback_condition": feedback_condition}
    # The library is rebuilt when the local stack restarts, so the key names the library scenario.
    assigned = client.post(
        f"/v1/operator/organizations/{organization_id}/scenarios", expected_status=201,
        step=f"assign seed-{folder.name} to {organization_id}",
        json_payload={"scenario_id": scenario_id, **arm},
        headers={"Idempotency-Key": f"seed-assign-{scenario_id}"},
    )
    run_path = f"/v1/assessment-runs/{assigned['run_id']}"
    policy = admin.get(run_path, step=f"read the seed-{folder.name} run")["run"]["policy"]
    desired = {**arm, **SEED_POLICY}
    patch = {key: value for key, value in desired.items() if policy.get(key) != value}
    if patch:
        admin.patch(run_path, step=f"set the seed-{folder.name} run policy", json_payload={"policy": patch})
    return assigned
