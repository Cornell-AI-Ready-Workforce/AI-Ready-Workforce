"""Register a library draft or publish its reviewed bundle as a new revision."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shlex
import sys
from uuid import UUID

import httpx

SCRIPT_ROOT = Path(__file__).resolve().parent
# aiw_ops_lib imports curation_sync as a top-level module.
for root in (SCRIPT_ROOT.parent, SCRIPT_ROOT):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from aiw_ops_lib.core import Ops, OpsError, report_error
from aiw_ops_lib.scenario_bundles import BASE, MANIFEST, digest, import_bundle, read_folder
from scripts.seed_units import require_folder_unit


def authored_bundle(manifest_path: Path) -> dict:
    if manifest_path.name != MANIFEST:
        raise ValueError(f"Expected a {MANIFEST} file: {manifest_path}")
    bundle = read_folder(manifest_path.parent)
    if bundle["manifest"].get("generation_mode") != "authored":
        raise ValueError("import-authored-assessment requires generation_mode: authored")
    require_folder_unit(manifest_path.parent, bundle)
    return bundle


def import_authored_assessment(ops: Ops, manifest_path: Path, *, available_to: str, slug: str | None) -> dict:
    bundle = authored_bundle(manifest_path)
    bundle["publish"] = None
    result = import_bundle(
        ops, bundle, slug=slug or manifest_path.parent.name, available_to=available_to, dry_run=False,
    )
    scenario_id = result["scenario_id"]
    # On replay the API reports the original import, even if the draft has since changed.
    if result["replayed"]:
        current = ops.get(f"{BASE}/{scenario_id}/bundle")
        if current["digest"] != result["digest"]:
            raise ValueError(f"Scenario {scenario_id} has changed since import. Review its current revision.")
    return {
        **result,
        "next_step": "human_review",
        "next_command": f"make publish-authored-assessment FAMILY={scenario_id} MANIFEST={shlex.quote(str(manifest_path))}",
    }


def publish_authored_assessment(ops: Ops, manifest_path: Path, family_id: UUID) -> dict:
    bundle = authored_bundle(manifest_path)
    if bundle["publish"] is None:
        raise ValueError("The reviewed publication template is missing.")
    current = ops.get(f"{BASE}/{family_id}/bundle")
    if current["bundle"]["publish"] is not None:
        raise ValueError("This scenario is already published.")
    if digest({**bundle, "publish": None}) != current["digest"]:
        raise ValueError("The reviewed folder differs from the library draft. Review the current revision.")
    return ops.request(
        "POST", f"{BASE}/{family_id}/push", body={"bundle": bundle, "expected_version": current["version"]},
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--base-url", default=os.getenv("AIW_API_BASE_URL", "http://127.0.0.1:8881"))
    parser.add_argument("--slug", help="Draft slug (default: manifest folder name)")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--available-to", help="Register the draft for all or one organization")
    action.add_argument("--publish", type=UUID, help="Publish the reviewed draft with this scenario ID")
    args = parser.parse_args()
    token = os.getenv("AIW_OPERATOR_TOKEN")
    if not token:
        parser.error("Set AIW_OPERATOR_TOKEN to a platform-operator access token")
    if args.publish and args.slug:
        parser.error("--slug applies only when registering a draft")
    manifest = args.manifest.resolve()
    try:
        with httpx.Client(base_url=args.base_url, headers={"Authorization": f"Bearer {token}"}, timeout=30) as client:
            ops = Ops(client)
            if args.publish:
                result = publish_authored_assessment(ops, manifest, args.publish)
            else:
                result = import_authored_assessment(ops, manifest, available_to=args.available_to, slug=args.slug)
    except OpsError as exc:
        return report_error(exc, as_json=False)
    except httpx.RequestError:
        print("Scenario API is unreachable. Check AIW_API_BASE_URL.", file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(f"Authored assessment failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
