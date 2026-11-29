from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

import yaml

SCRIPT_ROOT = Path(__file__).resolve().parent
API_ROOT = SCRIPT_ROOT.parent
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from scripts.curation_sync import load_material_groups, load_yaml
from scripts.generation_tooling import (
    DEFAULT_MINT_POLL_DEADLINE_SECONDS,
    add_connection_arguments,
    client_from_args,
)
from app.services.scenario_manifest import (
    REQUIRED_MANIFEST_KEYS as REQUIRED_MANIFEST_KEYS,
    build_draft_payload as build_draft_payload,
    build_intake_payload as build_intake_payload,
    check_material_hint_names,
    manifest_attempt_keys,
    validate_manifest_mapping,
)


IDEMPOTENCY_SUFFIX_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")


def load_manifest(path: Path) -> dict[str, Any]:
    try:
        payload = load_yaml(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"manifest not found: {path}") from exc
    except yaml.YAMLError as exc:
        raise ValueError(f"manifest is not valid YAML: {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"manifest must be a YAML mapping: {path}")
    validate_manifest_mapping(payload)
    materials_path = path.parent / payload["materials_dir"]
    load_material_groups(materials_path)
    available_names_by_attempt = {
        attempt_key: {
            material_path.name.lower()
            for material_path in (materials_path / attempt_key).rglob("*")
            if material_path.is_file()
            and not material_path.name.endswith(".metadata.yaml")
        }
        for attempt_key in manifest_attempt_keys(payload)
    }
    check_material_hint_names(payload, available_names_by_attempt)
    return payload


def validate_idempotency_suffix(value: str) -> str:
    if not IDEMPOTENCY_SUFFIX_PATTERN.fullmatch(value):
        raise ValueError(
            "idempotency suffix must be non-empty and contain only ASCII "
            "letters, digits, '.', '_', or '-'"
        )
    return value


def _suffix_arg(value: str) -> str:
    try:
        return validate_idempotency_suffix(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def manifest_idempotency_key(
    path: Path,
    *,
    idempotency_suffix: str | None = None,
) -> str:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    key = f"mint-{digest}"
    if idempotency_suffix is None:
        return key
    return f"{key}-{validate_idempotency_suffix(idempotency_suffix)}"


def mint_variant(
    *,
    manifest_path: Path,
    client,
    poll_deadline_seconds: float,
    poll_interval: float,
    idempotency_suffix: str | None = None,
) -> dict[str, Any]:
    if idempotency_suffix is not None:
        idempotency_suffix = validate_idempotency_suffix(idempotency_suffix)
    manifest = load_manifest(manifest_path)
    base_idempotency_key = manifest_idempotency_key(manifest_path)
    idempotency_key = manifest_idempotency_key(
        manifest_path,
        idempotency_suffix=idempotency_suffix,
    )
    intake = client.post(
        "/v1/business-context/packs",
        expected_status=201,
        step="create business context pack",
        json_payload=build_intake_payload(manifest),
    )
    pack_id = intake.get("id")
    if not isinstance(pack_id, str) or not pack_id:
        raise RuntimeError("create business context pack failed: id missing")
    accepted = client.post(
        f"/v1/business-context/packs/{pack_id}/draft-task-family",
        expected_status=202,
        step="draft task family",
        json_payload=build_draft_payload(manifest),
        headers={"Idempotency-Key": idempotency_key},
    )
    job_id = accepted.get("job_id")
    if not isinstance(job_id, str) or not job_id:
        raise RuntimeError("draft task family failed: job_id missing")
    result = client.poll_job(
        job_id,
        deadline_seconds=poll_deadline_seconds,
        interval_seconds=poll_interval,
    )
    family = (result.get("result") or {}).get("task_family")
    family_id = family.get("id") if isinstance(family, dict) else None
    if not isinstance(family_id, str) or not family_id:
        raise RuntimeError(
            f"generate job {job_id} completed without task family id"
        )
    validator_report = client.post(
        f"/v1/task-families/{family_id}/data-pack/validate",
        expected_status=200,
        step="validate generated data pack",
    )
    return {
        "manifest": str(manifest_path),
        "manifest_sha256": base_idempotency_key[5:],
        "idempotency_suffix": idempotency_suffix,
        "business_context_pack_id": pack_id,
        "generation_job_id": job_id,
        "task_family_id": family_id,
        "validator_report": validator_report,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Mint a generated task family from a versioned assessment manifest."
        )
    )
    parser.add_argument(
        "--manifest",
        required=True,
        type=Path,
        help="Path to manifest.yaml",
    )
    parser.add_argument(
        "--poll-deadline-seconds",
        type=float,
        default=DEFAULT_MINT_POLL_DEADLINE_SECONDS,
        help="Operator deadline for the durable generate job",
    )
    parser.add_argument("--poll-interval", type=float, default=1.0)
    parser.add_argument(
        "--idempotency-suffix",
        type=_suffix_arg,
        help=(
            "Explicit ASCII letter/digit/._- suffix for a deliberate fresh "
            "submission; reusing the suffix remains idempotent"
        ),
    )
    add_connection_arguments(parser)
    return parser


def main() -> int:
    args = _parser().parse_args()
    try:
        result = mint_variant(
            manifest_path=args.manifest.resolve(),
            client=client_from_args(args),
            poll_deadline_seconds=args.poll_deadline_seconds,
            poll_interval=args.poll_interval,
            idempotency_suffix=args.idempotency_suffix,
        )
    except (RuntimeError, ValueError) as exc:
        print(f"mint-variant failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
