from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

import yaml

SCRIPT_ROOT = Path(__file__).resolve().parent
API_ROOT = SCRIPT_ROOT.parent
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from scripts.generation_tooling import (
    add_connection_arguments,
    client_from_args,
)


def load_publish_payload(
    manifest_path: Path,
    *,
    template_path: Path | None = None,
) -> dict[str, Any]:
    try:
        manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"manifest not found: {manifest_path}") from exc
    except yaml.YAMLError as exc:
        raise ValueError(f"manifest is not valid YAML: {manifest_path}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise ValueError(f"manifest must be a YAML mapping: {manifest_path}")
    if template_path is None:
        template_name = manifest.get("publish_template")
        if not isinstance(template_name, str) or not template_name.strip():
            raise ValueError(
                f"manifest publish_template is required: {manifest_path}"
            )
        template_path = manifest_path.parent / template_name
    try:
        payload = yaml.safe_load(template_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"publish template not found: {template_path}") from exc
    except yaml.YAMLError as exc:
        raise ValueError(
            f"publish template is not valid YAML: {template_path}: {exc}"
        ) from exc
    if not isinstance(payload, dict):
        raise ValueError(f"publish template must be a YAML mapping: {template_path}")
    if not isinstance(payload.get("governance_policy"), dict):
        raise ValueError("publish template missing required mappings: governance_policy")
    return payload


def publish_family(
    *,
    family_id: str,
    manifest_path: Path,
    template_path: Path | None,
    client,
) -> dict[str, Any]:
    payload = load_publish_payload(
        manifest_path,
        template_path=template_path,
    )
    reviewed = client.post(
        f"/v1/task-families/{family_id}/review",
        expected_status=200,
        step="approve task family review",
        json_payload={
            "decision": "approve",
            "review_note": payload.get("approver_note"),
        },
    )
    published = client.post(
        f"/v1/task-families/{family_id}/publish",
        expected_status=200,
        step="publish task family",
        json_payload=payload,
    )
    return {
        "task_family_id": family_id,
        "review_status": reviewed.get("status"),
        "publish_status": published.get("status"),
        "template_lifecycle_status": published.get(
            "template_lifecycle_status"
        ),
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Approve and publish a curated task family using the gate payload "
            "stored next to its manifest."
        )
    )
    parser.add_argument("--family", required=True, help="Task family id")
    parser.add_argument(
        "--manifest",
        required=True,
        type=Path,
        help="Path to the family manifest.yaml",
    )
    parser.add_argument(
        "--template",
        type=Path,
        help="Override the publish template named by the manifest",
    )
    add_connection_arguments(parser, allow_operator_library=True)
    return parser


def main() -> int:
    args = _parser().parse_args()
    try:
        result = publish_family(
            family_id=args.family,
            manifest_path=args.manifest.resolve(),
            template_path=args.template.resolve() if args.template else None,
            client=client_from_args(args),
        )
    except (RuntimeError, ValueError) as exc:
        print(f"publish-family failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
