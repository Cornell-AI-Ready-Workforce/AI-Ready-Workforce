from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import sys
from typing import Any

SCRIPT_ROOT = Path(__file__).resolve().parent
API_ROOT = SCRIPT_ROOT.parent
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from scripts.generation_tooling import (
    add_connection_arguments,
    client_from_args,
)


def load_participants(csv_path: Path) -> list[dict[str, str]]:
    try:
        handle = csv_path.open("r", encoding="utf-8", newline="")
    except FileNotFoundError as exc:
        raise ValueError(f"participant CSV not found: {csv_path}") from exc
    with handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or "email" not in reader.fieldnames:
            raise ValueError("participant CSV requires an email column")
        participants: list[dict[str, str]] = []
        seen: set[str] = set()
        for row_number, row in enumerate(reader, start=2):
            email = str(row.get("email") or "").strip().lower()
            if "@" not in email or email.startswith("@") or email.endswith("@"):
                raise ValueError(
                    f"participant CSV row {row_number} has invalid email: {email!r}"
                )
            if email in seen:
                raise ValueError(f"participant CSV has duplicate email: {email}")
            seen.add(email)
            label = str(
                row.get("participant_label")
                or row.get("name")
                or email
            ).strip()
            if not label:
                raise ValueError(
                    f"participant CSV row {row_number} has empty participant label"
                )
            participants.append(
                {
                    "participant_email": email,
                    "participant_label": label,
                }
            )
    if not participants:
        raise ValueError("participant CSV contains no participant rows")
    return participants


def batch_participants(
    *,
    run_id: str,
    csv_path: Path,
    client,
    dry_run: bool,
) -> dict[str, Any]:
    participants = load_participants(csv_path)
    client.get(
        f"/v1/assessment-runs/{run_id}",
        step="validate assessment run",
    )
    if dry_run:
        return {
            "run_id": run_id,
            "dry_run": True,
            "participant_count": len(participants),
            "participants": participants,
        }

    results: list[dict[str, Any]] = []
    for payload in participants:
        participant = client.post(
            f"/v1/assessment-runs/{run_id}/participants",
            expected_status=201,
            step=f"create participant {payload['participant_email']}",
            json_payload=payload,
        )
        participant_id = participant.get("id")
        if not isinstance(participant_id, str) or not participant_id:
            raise RuntimeError(
                f"create participant {payload['participant_email']} failed: id missing"
            )
        delivery = client.post(
            f"/v1/assessment-participants/{participant_id}/send-invite",
            expected_status=202,
            step=f"queue invite {payload['participant_email']}",
        )
        results.append(
            {
                "participant_id": participant_id,
                "participant_email": payload["participant_email"],
                "participant_label": payload["participant_label"],
                "status": participant.get("status"),
                "start_url": participant.get("start_url"),
                "invite_status": delivery.get("status"),
                "invite_delivery_id": delivery.get("id"),
                "invite_job_id": delivery.get("job_id"),
            }
        )
    return {
        "run_id": run_id,
        "dry_run": False,
        "participant_count": len(results),
        "participants": results,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Create assessment participants from CSV and send their invites."
        )
    )
    parser.add_argument("--run", required=True, help="Assessment run id")
    parser.add_argument("--file", required=True, type=Path, help="Participant CSV")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and print rows without creating participants or sending invites",
    )
    add_connection_arguments(parser)
    return parser


def main() -> int:
    args = _parser().parse_args()
    try:
        result = batch_participants(
            run_id=args.run,
            csv_path=args.file.resolve(),
            client=client_from_args(args),
            dry_run=args.dry_run,
        )
    except (RuntimeError, ValueError) as exc:
        print(f"batch-participants failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
