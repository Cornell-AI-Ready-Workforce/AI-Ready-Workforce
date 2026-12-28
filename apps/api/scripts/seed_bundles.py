"""Import seed folders into the scenario library and assign them to an organization.

A seed keeps its slug across revisions. Only changed content creates a revision. The
platform operator signs in with the stack's AIW_PLATFORM_OPERATOR_EMAILS and
AIW_PLATFORM_OPERATOR_PASSWORD.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any

import httpx

SCRIPT_ROOT = Path(__file__).resolve().parent
API_ROOT = SCRIPT_ROOT.parent
REPO_ROOT = API_ROOT.parents[1]
for root in (API_ROOT, SCRIPT_ROOT):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from aiw_ops_lib.core import OpsError
from aiw_ops_lib.scenario_bundles import BASE, digest, read_folder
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
        raise RuntimeError(f"Operator sign-in failed: {type(exc).__name__}") from None
    if response.status_code == 404:
        raise RuntimeError(
            "operator sign-in is disabled on this API: start it with "
            "AIW_PLATFORM_OPERATOR_EMAILS and AIW_PLATFORM_OPERATOR_PASSWORD"
        )
    if response.status_code == 401:
        raise RuntimeError(
            "operator sign-in refused (HTTP 401): check that AIW_PLATFORM_OPERATOR_EMAILS and "
            "AIW_PLATFORM_OPERATOR_PASSWORD match the running stack"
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


class SeedEnvironment:
    """Share one version check within a seed command, including any bootstrap step."""

    def __init__(self) -> None:
        self._verified_url: str | None = None

    def check_version(self, base_url: str, version: dict) -> None:
        if version.get("production") is not False:
            raise RuntimeError("The seed requires a verified non-production API")
        self._verified_url = base_url

    def verify(self, client: PipelineClient) -> None:
        if self._verified_url != client.base_url:
            self.check_version(client.base_url, client.get("/v1/meta/version", step="verify seed environment"))


def _update_seed(client: PipelineClient, scenario: dict, bundle: dict, headers: dict, registration: dict) -> dict:
    scenario_id, slug = scenario["id"], scenario["slug"]
    path = f"{BASE}/{scenario_id}"
    latest = client.get(f"{path}/revisions", step=f"read {slug} revisions")["items"][-1]
    wanted = digest(bundle)
    if latest["digest"] != wanted:
        if registration["availability"] == "restricted":
            raise RuntimeError(f"{slug} changed after its import. Smoke never pushes a scenario")
        # A matching slug alone does not authorize overwriting an unrelated library scenario.
        original = client.get(f"{path}/bundle?version=1", step=f"read the original {slug} import")
        replay = client.post(
            f"{BASE}/import", expected_status=200, step=f"verify the original {slug} seed", headers=headers,
            json_payload={**registration, "bundle": original["bundle"], "dry_run": True},
        )
        if replay["scenario_id"] != scenario_id:
            raise RuntimeError(f"{slug} is not the original seed scenario")
        result = client.post(
            f"{path}/push", expected_status=(200, 409), step=f"push {slug}",
            json_payload={"expected_version": latest["version"], "bundle": bundle, "dry_run": False},
        )
        if result.get("error_code") == "stale_version":
            # Only accept a racing push if it installed this exact folder.
            latest = client.get(f"{path}/revisions", step=f"verify concurrent {slug} push")["items"][-1]
            if latest["digest"] != wanted:
                raise RuntimeError(f"{slug} changed to different content during seeding")
        elif "error_code" in result:
            raise RuntimeError(f"push {slug} failed: {result['error_code']}")
        else:
            latest = result
    return {
        "scenario_id": scenario_id, "slug": slug, "version": latest["version"], "digest": latest["digest"],
        "status": "published" if bundle["publish"] is not None else "draft", "dry_run": False,
    }


def import_seed(
    client: PipelineClient, folder: Path, *, slug: str, name: str | None = None, smoke_org: str | None = None,
    environment: SeedEnvironment | None = None,
) -> dict[str, Any]:
    """Import a new seed or push a changed folder to its registered scenario. Name overrides the manifest."""
    try:
        bundle = read_folder(folder)
    except OpsError as exc:
        raise ValueError(f"seed folder {folder}: {exc}") from None
    require_folder_unit(folder, bundle)
    if name is not None:
        bundle["manifest"]["name"] = name
    if smoke_org is not None:
        # One scenario for each organization and content. A push could reach an organization that an operator added.
        # The digest also covers the full slug, because the server limits the slug and the import key.
        content = hashlib.sha256(f"{slug}\n{smoke_org}\n{digest(bundle)}".encode()).hexdigest()[:16]
        slug = f"{slug[:96].rstrip('-')}-{content}"
    (environment or SeedEnvironment()).verify(client)
    registration = {"slug": slug, "availability": "all"}
    if smoke_org is not None:
        registration.update(availability="restricted", organization_id=smoke_org)
    library = "/v1/operator/scenario-library"
    created = client.post(library, expected_status=(200, 409), step="ensure the scenario library")
    if "organization_id" not in created:
        # Concurrent library creation can lose the unique insert. Confirm the winner exists.
        client.post(library, expected_status=200, step="confirm the scenario library")
    headers = {"Idempotency-Key": f"seed-import-{slug}"}
    catalog = client.get("/v1/operator/scenarios", step=f"find {slug}")
    for scenario in catalog["items"]:
        if scenario["slug"] == slug:
            if smoke_org is not None and (
                scenario["availability"] != "restricted" or scenario["organization_id"] != smoke_org
                or any(org["organization_id"] != smoke_org for org in scenario["organizations"])
            ):
                raise RuntimeError(f"{slug} is not restricted to the smoke organization")
            return _update_seed(client, scenario, bundle, headers, registration)
    return client.post(
        f"{BASE}/import", expected_status=(200, 201), step=f"import {slug}", headers=headers,
        json_payload={**registration, "bundle": bundle},
    )


def _assign_revision(client: PipelineClient, organization_id: str, seed: dict, arm: dict) -> dict:
    path = f"/v1/operator/organizations/{organization_id}/scenarios"
    scenario_id, version = seed["scenario_id"], seed["version"]

    def assign(source_version: int) -> dict:
        # The first pin uses the original seed key. A later revision needs its own tenant copy.
        key = f"seed-assign-{scenario_id}"
        if source_version != 1:
            key += f"-v{source_version}"
        return client.post(
            path, expected_status=201, step=f"assign {seed['slug']} to {organization_id}",
            json_payload={"scenario_id": scenario_id, **arm}, headers={"Idempotency-Key": key},
        )

    if version > 1:
        active = client.get(path, step="read current seed assignments")["items"]
        for item in active:
            if item["scenario_id"] == scenario_id and item["source_version"] < version:
                # Replay the seed key to distinguish the old pin from a manual assignment.
                if assign(item["source_version"])["id"] != item["id"]:
                    raise RuntimeError(f"{seed['slug']} has a different active assignment")
                # The server refuses the removal if another assignment replaced the pin meanwhile.
                client.request(
                    "DELETE", f"{path}/{scenario_id}?assignment_id={item['id']}", expected_status=200,
                    step="remove older seed pin",
                )
    assigned = assign(version)
    if assigned["source_version"] != version or assigned["removed_at"] is not None:
        raise RuntimeError(f"{seed['slug']} has no active assignment for version {version}")
    current = client.get(path, step="verify active seed assignment")["items"]
    if not any(
        item["scenario_id"] == scenario_id and item["id"] == assigned["id"]
        and item["source_version"] == version and item["removed_at"] is None
        for item in current
    ):
        raise RuntimeError(f"{seed['slug']} lost its active assignment for version {version}")
    return assigned


def _seed_preflight(client: PipelineClient, admin: PipelineClient, organization_id: str) -> None:
    if client.base_url != admin.base_url:
        raise RuntimeError("The seed operator and admin must use the same API")
    session = admin.get("/v1/auth/session", step="verify seed admin")
    if session.get("role") != "admin" or session.get("organization_id") != organization_id:
        raise RuntimeError("The seed requires an admin token for the target organization")


def _seed_slug(folder: Path) -> str:
    folder = folder.resolve()
    if folder.parent == REPO_ROOT / "examples/assessments/mint-manifests":
        return f"seed-{folder.name}"
    # The path identifies the scenario across content edits. Omit the checkout root
    # so another checkout can use the same assignment. Keep private paths out of slugs.
    identity = folder.relative_to(REPO_ROOT) if folder.is_relative_to(REPO_ROOT) else folder
    return "seed-local-" + hashlib.sha256(identity.as_posix().encode()).hexdigest()


def seed_bundle(
    client: PipelineClient,
    manifest: Path,
    organization_id: str,
    *,
    admin: PipelineClient,
    feedback_condition: str = "ai_feedback",
    smoke: bool = False,
    environment: SeedEnvironment | None = None,
) -> dict[str, Any]:
    """Assign a seed and set its run policy. A smoke scenario belongs to one organization and one content."""
    if manifest.name != "manifest.yaml":
        raise ValueError(f"a seed folder holds its manifest as manifest.yaml: {manifest}")
    folder = manifest.parent
    _seed_preflight(client, admin, organization_id)
    seed = import_seed(
        client, folder, slug=f"smoke-{folder.name}" if smoke else _seed_slug(folder),
        smoke_org=organization_id if smoke else None, environment=environment,
    )
    arm = {"condition_assignment": "fixed", "feedback_condition": feedback_condition}
    # Unpin and assign are separate requests. Serialize local seeders so neither removes the other's new pin.
    url = httpx.URL(client.base_url)
    host = "localhost" if url.host in {"127.0.0.1", "::1"} else url.host
    key = hashlib.sha256(f"{url.scheme}:{host}:{url.port}:{seed['scenario_id']}".encode()).hexdigest()
    descriptor = os.open(f"/tmp/aiw-seed-{key}.lock", os.O_CREAT | os.O_RDONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor) as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        assigned = _assign_revision(client, organization_id, seed, arm)
    run_path = f"/v1/assessment-runs/{assigned['run_id']}"
    run = admin.get(run_path, step=f"read the {seed['slug']} run")["run"]
    if run.get("status") != "active":
        raise RuntimeError(f"{seed['slug']} needs an active run. Check the assigned run before seeding again.")
    policy = run["policy"]
    desired = {**arm, **SEED_POLICY}
    patch = {key: value for key, value in desired.items() if policy.get(key) != value}
    if patch:
        admin.patch(run_path, step=f"set the {seed['slug']} run policy", json_payload={"policy": patch})
    return assigned
