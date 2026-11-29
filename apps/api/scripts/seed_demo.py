from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time
from typing import Any

SCRIPT_ROOT = Path(__file__).resolve().parent
API_ROOT = SCRIPT_ROOT.parent
REPO_ROOT = SCRIPT_ROOT.parents[2]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from scripts.generation_tooling import (
    add_connection_arguments,
    client_from_args,
)
from scripts.seed_bundles import operator_client, seed_bundle


DEFAULT_MANIFEST = (
    REPO_ROOT
    / "examples"
    / "assessments"
    / "mint-manifests"
    / "generator-smoke"
    / "manifest.yaml"
)
# seed_internal_testing.py still mints its families; it imports the template and the provider check.
DEFAULT_PUBLISH_TEMPLATE = DEFAULT_MANIFEST.parent / "publish.yaml"


def require_seed_provider(
    family: dict[str, Any],
    *,
    live_provider: bool,
) -> None:
    diagnostics = family.get("generation_diagnostics")
    provider = (
        diagnostics.get("model_provider")
        if isinstance(diagnostics, dict)
        else None
    )
    if not live_provider and provider != "smoke":
        raise RuntimeError(
            "deterministic demo seed requires AIW_MODEL_PROVIDER=smoke; "
            f"observed provider={provider!r}. Pass --live-provider only when "
            "a live generation run is intended."
        )


def seed_demo(args: argparse.Namespace) -> dict[str, Any]:
    started = time.monotonic()
    manifest_path = args.manifest.resolve()
    client = client_from_args(args)
    client.get("/health", step="API health")
    assigned = seed_bundle(operator_client(args.base_url), manifest_path, str(args.tenant_id), admin=client)
    family = client.get(
        f"/v1/task-families/{assigned['task_family_id']}",
        step="read the assigned demo family",
    )
    run = client.get(
        f"/v1/assessment-runs/{assigned['run_id']}",
        step="read the assigned demo run",
    )["run"]
    return {
        "status": "seeded",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "wall_clock_seconds": round(time.monotonic() - started, 3),
        "manifest": str(manifest_path),
        "scenario_id": assigned["scenario_id"],
        "scenario_slug": assigned["scenario_slug"],
        "task_family_id": assigned["task_family_id"],
        "task_family_status": family.get("status"),
        "assessment_run_id": assigned["run_id"],
        "assessment_run_status": run.get("status"),
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Seed the demo: import the synthetic support sample into the scenario "
            "library and assign it to the demo organization, which creates its run."
        )
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST,
        help="Demo assessment manifest; its folder is the library bundle",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("/tmp/aiw_seed_manifest.json"),
    )
    add_connection_arguments(parser)
    return parser


def main() -> int:
    args = _parser().parse_args()
    try:
        result = seed_demo(args)
    except (RuntimeError, ValueError) as exc:
        print(f"seed-demo failed: {exc}", file=sys.stderr)
        return 1
    encoded = json.dumps(result, indent=2, sort_keys=True) + "\n"
    output_path = args.output.resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(encoded, encoding="utf-8")
    print(encoded, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
