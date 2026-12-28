from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tempfile
from typing import Any

SCRIPT_ROOT = Path(__file__).resolve().parent
API_ROOT = SCRIPT_ROOT.parent
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from scripts.convert_materials import convert_materials_dir
from scripts.generation_tooling import (
    add_connection_arguments,
    client_from_args,
)
from scripts.scenario_material_files import load_material_groups, load_yaml as load_yaml


HTML_MATERIAL_FORMATS = "html_v1"


def material_groups(
    materials_dir: Path,
    *,
    material_formats: str | None,
) -> dict[str, list[dict[str, Any]]]:
    """The materials a family stores: converted to the HTML formats when its
    flow_config.material_formats is html_v1 (H34), else as authored."""
    grouped = load_material_groups(materials_dir)
    if material_formats != HTML_MATERIAL_FORMATS:
        return grouped
    with tempfile.TemporaryDirectory() as directory:
        converted = Path(directory) / "materials"
        convert_materials_dir(materials_dir, converted)
        return load_material_groups(converted)


def curate_family(
    *,
    family_id: str,
    materials_dir: Path,
    client,
    review_note: str,
    validate: bool = True,
) -> dict[str, Any]:
    grouped = load_material_groups(materials_dir)
    family = client.get(
        f"/v1/task-families/{family_id}",
        step="read task family",
    )
    family_status = family.get("status")
    allowed_statuses = {"generated", "review_changes_requested"}
    if family_status not in allowed_statuses:
        raise RuntimeError(
            f"task family {family_id} cannot synchronize materials in status "
            f"{family_status}"
        )
    attempts = (family.get("flow_config") or {}).get("attempts")
    if not isinstance(attempts, list) or not attempts:
        raise RuntimeError(
            f"task family {family_id} has no declared flow attempts"
        )
    pack_by_attempt: dict[str, str] = {}
    for attempt in attempts:
        if not isinstance(attempt, dict):
            raise RuntimeError(
                f"task family {family_id} has an invalid flow attempt"
            )
        key = attempt.get("key")
        pack_id = attempt.get("source_pack_id")
        if not isinstance(key, str) or not isinstance(pack_id, str):
            raise RuntimeError(
                f"task family {family_id} attempt is missing key/source_pack_id"
            )
        pack_by_attempt[key] = pack_id
    expected = set(pack_by_attempt)
    supplied = set(grouped)
    if supplied != expected:
        raise ValueError(
            "materials attempt directories must exactly match the family flow: "
            f"expected={sorted(expected)} supplied={sorted(supplied)}"
        )
    grouped = material_groups(
        materials_dir,
        material_formats=(family.get("flow_config") or {}).get("material_formats"),
    )

    synchronized: list[dict[str, Any]] = []
    for attempt_key in sorted(pack_by_attempt):
        pack_id = pack_by_attempt[attempt_key]
        updated = client.patch(
            f"/v1/source-packs/{pack_id}",
            step=f"synchronize source pack for {attempt_key}",
            json_payload={"materials": grouped[attempt_key]},
        )
        approved = client.post(
            f"/v1/source-packs/{pack_id}/approve",
            expected_status=200,
            step=f"approve source pack for {attempt_key}",
            json_payload={"review_note": review_note},
        )
        synchronized.append(
            {
                "attempt_key": attempt_key,
                "source_pack_id": pack_id,
                "material_count": len(grouped[attempt_key]),
                "status": approved.get("status"),
                "approved_by": approved.get("approved_by"),
                "updated_at": updated.get("updated_at"),
            }
        )

    result = {
        "task_family_id": family_id,
        "materials_dir": str(materials_dir),
        "source_packs": synchronized,
    }
    if validate:
        validator_report = client.post(
            f"/v1/task-families/{family_id}/data-pack/validate",
            expected_status=200,
            step="validate curated data pack",
        )
        if validator_report.get("valid") is not True:
            raise RuntimeError(
                "curated data-pack validation failed: "
                f"{validator_report.get('error')}"
            )
        result["validator_report"] = validator_report
    return result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Synchronize local curated materials into every source pack "
            "declared by a generated task family."
        )
    )
    parser.add_argument("--family", required=True, help="Task family id")
    parser.add_argument(
        "--dir",
        required=True,
        type=Path,
        help="Materials directory grouped by attempt key",
    )
    parser.add_argument(
        "--review-note",
        default=(
            "Authenticated operator synchronized and approved local assessment "
            "materials."
        ),
    )
    add_connection_arguments(parser)
    return parser


def main() -> int:
    args = _parser().parse_args()
    try:
        result = curate_family(
            family_id=args.family,
            materials_dir=args.dir.absolute(),
            client=client_from_args(args),
            review_note=args.review_note,
        )
    except (RuntimeError, ValueError) as exc:
        print(f"curate-sync failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
