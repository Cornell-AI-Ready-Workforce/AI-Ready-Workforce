from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Any


SCRIPT_ROOT = Path(__file__).resolve().parent
API_ROOT = SCRIPT_ROOT.parent
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from scripts.curation_sync import material_groups
from scripts.generation_tooling import (
    add_connection_arguments,
    client_from_args,
)
from scripts.mint_variant import load_manifest


DEFAULT_REVIEW_NOTE = (
    "Authenticated operator synchronized and approved local assessment materials."
)


def sync_family(
    *,
    family_id: str,
    manifest_path: Path,
    client,
    review_note: str = DEFAULT_REVIEW_NOTE,
) -> dict[str, Any]:
    manifest = load_manifest(manifest_path)
    if manifest.get("generation_mode") != "authored":
        raise ValueError("family sync requires generation_mode: authored")
    # Activation keeps the family's stored material formats and refuses another (H5, H34); a family
    # created before H34 has none and keeps its materials as authored.
    family = client.get(f"/v1/task-families/{family_id}", step="read task family")
    stored = (family.get("flow_config") or {}).get("material_formats")
    updated = client.post(
        f"/v1/task-families/{family_id}/activate",
        expected_status=200,
        step="activate complete authored family",
        json_payload={
            "variant_count": manifest["variant_intent"]["variant_count"],
            "authored_content": manifest["authored_content"],
            "flow_config": manifest["flow_config"],
            "source_packs": material_groups(
                manifest_path.parent / manifest["materials_dir"], material_formats=stored,
            ),
            "review_note": review_note,
        },
    )
    if updated.get("id") != family_id:
        raise RuntimeError("family sync returned a different task family id")
    return {
        "manifest": str(manifest_path),
        "task_family_id": family_id,
        "family": updated,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Update a published task family in place from an authored manifest."
    )
    parser.add_argument("--family", required=True, help="Published task family id")
    parser.add_argument("--manifest", required=True, type=Path, help="Path to manifest.yaml")
    parser.add_argument("--review-note", default=DEFAULT_REVIEW_NOTE)
    add_connection_arguments(parser)
    return parser


def main() -> int:
    args = _parser().parse_args()
    try:
        result = sync_family(
            family_id=args.family,
            manifest_path=args.manifest.resolve(),
            client=client_from_args(args),
            review_note=args.review_note,
        )
    except (RuntimeError, ValueError) as exc:
        print(f"sync-family failed: {exc}", file=sys.stderr)
        return 1
    family = result["family"]
    print(f"activated {family['id']} v{family['version']} at {family['activated_at']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
