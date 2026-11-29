from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any


SCRIPT_ROOT = Path(__file__).resolve().parent
API_ROOT = SCRIPT_ROOT.parent
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

# This script talks to the API over HTTP and never opens a database. The
# manifest validators it shares with the API import app.db.session, which
# builds Settings at import time and rejects an empty AIW_DATABASE_URL. The
# in-memory SQLite URL satisfies that import; any database access fails loudly.
HTTP_ONLY_DATABASE_URL = "sqlite://"
os.environ.setdefault("AIW_DATABASE_URL", HTTP_ONLY_DATABASE_URL)

from scripts.curation_sync import curate_family
from scripts.generation_tooling import (
    add_connection_arguments,
    client_from_args,
)
from scripts.mint_variant import (
    DEFAULT_MINT_POLL_DEADLINE_SECONDS,
    load_manifest,
    mint_variant,
    validate_idempotency_suffix,
)


DEFAULT_REVIEW_NOTE = (
    "Authenticated operator synchronized and approved the authored assessment materials."
)


def import_authored_assessment(
    *,
    manifest_path: Path,
    client,
    poll_deadline_seconds: float,
    poll_interval: float,
    idempotency_suffix: str | None,
    review_note: str,
) -> dict[str, Any]:
    manifest = load_manifest(manifest_path)
    if manifest.get("generation_mode") != "authored":
        raise ValueError(
            "import-authored-assessment requires generation_mode: authored"
        )
    materials_dir = manifest_path.parent / manifest["materials_dir"]
    mint_result = mint_variant(
        manifest_path=manifest_path,
        client=client,
        poll_deadline_seconds=poll_deadline_seconds,
        poll_interval=poll_interval,
        idempotency_suffix=idempotency_suffix,
    )
    family_id = mint_result["task_family_id"]
    curation_result = curate_family(
        family_id=family_id,
        materials_dir=materials_dir,
        client=client,
        review_note=review_note,
    )
    return {
        **mint_result,
        "materials_dir": str(materials_dir),
        "source_packs": curation_result["source_packs"],
        "mint_validator_report": mint_result["validator_report"],
        "validator_report": curation_result["validator_report"],
        "publish_status": "not_published",
        "next_step": "human_review",
        "next_command": (
            f"make publish-family FAMILY={family_id} MANIFEST={manifest_path}"
        ),
    }


def _suffix_arg(value: str) -> str:
    try:
        return validate_idempotency_suffix(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Mint and curate a versioned authored assessment, stopping before "
            "the human review and publish gate."
        )
    )
    parser.add_argument(
        "--manifest",
        required=True,
        type=Path,
        help="Path to an authored manifest.yaml",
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
    parser.add_argument("--review-note", default=DEFAULT_REVIEW_NOTE)
    add_connection_arguments(parser, allow_operator_library=True)
    return parser


def main() -> int:
    args = _parser().parse_args()
    try:
        result = import_authored_assessment(
            manifest_path=args.manifest.resolve(),
            client=client_from_args(args),
            poll_deadline_seconds=args.poll_deadline_seconds,
            poll_interval=args.poll_interval,
            idempotency_suffix=args.idempotency_suffix,
            review_note=args.review_note,
        )
    except (KeyError, RuntimeError, ValueError) as exc:
        print(f"import-authored-assessment failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
