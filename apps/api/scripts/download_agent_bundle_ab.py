from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

API_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = API_ROOT.parents[1]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app.services.agent_bundle_ab import (
    ExportValidationError,
    build_ab_packets,
    pricing_preflight,
    qualify_export_pair,
    select_latest_for_evaluator_packets,
    select_latest_three,
)


from scripts.research_export_client import download_research_export


TARGET_MODEL = "gemini/gemini-3.7-flash"


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download and verify the newest three complete internal-QA research exports."
    )
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--organization-id", required=True)
    parser.add_argument("--max-runs", type=int, default=30)
    parser.add_argument(
        "--holdout-evaluator-packets",
        type=int,
        help="Select newest qualifying runs until this 12-or-more evaluator-packet target is met.",
    )
    parser.add_argument("--output-root", type=Path, default=REPO_ROOT / "tmp" / "agent-bundle-ab")
    args = parser.parse_args(argv)
    if args.max_runs < 3:
        raise SystemExit("--max-runs must be at least 3")
    if args.holdout_evaluator_packets is not None and args.holdout_evaluator_packets < 12:
        raise SystemExit("--holdout-evaluator-packets must be at least 12")
    return args


def _request(url: str, *, token: str) -> tuple[bytes, dict[str, str]]:
    request = Request(
        url,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json, application/zip"},
    )
    try:
        with urlopen(request, timeout=60) as response:  # The operator supplies the export URL.
            return response.read(), {key.lower(): value for key, value in response.headers.items()}
    except HTTPError as exc:
        raise RuntimeError(f"research_export_http_error:{exc.code}") from exc
    except URLError as exc:
        raise RuntimeError("research_export_connection_failed") from exc


def _run_time(row: dict[str, Any]) -> str:
    for key in ("completed_at", "updated_at", "created_at"):
        value = row.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _write_jsonl(path: Path, rows: list[dict[str, Any]] | tuple[dict[str, Any], ...]) -> None:
    body = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows)
    path.write_text(body, encoding="utf-8")


def _source_sha() -> str:
    completed = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def main() -> int:
    args = parse_args()
    token = getpass.getpass("Platform operator API token: ")
    if not token:
        raise SystemExit("token required")
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output = args.output_root / timestamp
    output.mkdir(parents=True, exist_ok=False)
    base_url = args.base_url.rstrip("/")
    organization_id = quote(args.organization_id, safe="")
    runs_url = (
        f"{base_url}/v1/operator/organizations/{organization_id}/assessment-runs"
    )
    list_body, _headers = _request(runs_url, token=token)
    try:
        payload = json.loads(list_body)
    except json.JSONDecodeError as exc:
        raise SystemExit("assessment run list was not JSON") from exc
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise SystemExit("assessment run list is malformed")
    candidates = sorted(
        [row for row in items if isinstance(row, dict) and isinstance(row.get("id"), str)],
        key=lambda row: (_run_time(row), str(row["id"])),
        reverse=True,
    )[: args.max_runs]

    qualified = []
    rejected: list[dict[str, str]] = []
    for row in candidates:
        run_id = str(row["id"])
        run_directory = output / "exports" / run_id
        run_directory.mkdir(parents=True, exist_ok=False)
        paths: dict[str, Path] = {}
        hashes: dict[str, str] = {}
        try:
            for kind in ("raw", "derived"):
                response = download_research_export(
                    f"{runs_url}/{quote(run_id, safe='')}/research-export",
                    kind=kind, headers={"Authorization": f"Bearer {token}"},
                )
                body = response.content
                expected = response.headers.get("x-export-sha256")
                actual = hashlib.sha256(body).hexdigest()
                if expected is None or expected != actual:
                    raise ExportValidationError(f"{kind}_response_checksum_mismatch")
                path = run_directory / f"{kind}.zip"
                path.write_bytes(body)
                paths[kind] = path
                hashes[kind] = actual
            pair = qualify_export_pair(
                paths["raw"],
                paths["derived"],
                raw_archive_sha256=hashes["raw"],
                derived_archive_sha256=hashes["derived"],
                completed_at=_run_time(row),
            )
        except (ExportValidationError, RuntimeError) as exc:
            rejected.append({"run_id": run_id, "reason": str(exc)})
            continue
        qualified.append(pair)
        qualified_packet_count = sum(len(item.qa_session_ids) for item in qualified)
        if args.holdout_evaluator_packets is None and len(qualified) == 3:
            break
        if (
            args.holdout_evaluator_packets is not None
            and qualified_packet_count >= args.holdout_evaluator_packets
        ):
            break

    selected = (
        select_latest_three(qualified)
        if args.holdout_evaluator_packets is None
        else select_latest_for_evaluator_packets(
            qualified,
            minimum_packet_count=args.holdout_evaluator_packets,
        )
    )
    source_sha = _source_sha()
    assistant_packets: list[dict[str, Any]] = []
    evaluator_packets: list[dict[str, Any]] = []
    references: list[dict[str, Any]] = []
    for pair in selected:
        bundle = build_ab_packets(pair, source_sha=source_sha)
        assistant_packets.extend(bundle.assistant_packets)
        evaluator_packets.extend(bundle.evaluator_packets)
        references.extend(bundle.historical_references)
    preflight = pricing_preflight(selected, model_id=TARGET_MODEL)
    _write_jsonl(output / "assistant_packets.jsonl", assistant_packets)
    _write_jsonl(output / "evaluator_packets.jsonl", evaluator_packets)
    _write_jsonl(output / "historical_references.jsonl", references)
    selection = {
        "schema": "agent_bundle_ab_selection_v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_sha": source_sha,
        "organization_id": args.organization_id,
        "target_model": TARGET_MODEL,
        "selection_policy": {
            "mode": "latest_three"
            if args.holdout_evaluator_packets is None
            else "minimum_evaluator_packets",
            "minimum_evaluator_packets": args.holdout_evaluator_packets,
        },
        "selected_runs": [
            {
                "run_id": pair.run_id,
                "completed_at": pair.completed_at,
                "raw_archive_sha256": pair.raw.archive_sha256,
                "derived_archive_sha256": pair.derived.archive_sha256,
                "qa_session_count": len(pair.qa_session_ids),
            }
            for pair in selected
        ],
        "assistant_packet_count": len(assistant_packets),
        "evaluator_packet_count": len(evaluator_packets),
        "pricing_preflight": preflight,
        "rejected_runs": rejected,
    }
    selection["selection_hash"] = hashlib.sha256(
        json.dumps(selection, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()
    (output / "selection.json").write_text(
        json.dumps(selection, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
