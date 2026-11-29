from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from app.sim.browser import BrowserError
from scripts.candidate_workspace_qa.brief import (
    run_cowork_brief_qa,
)
from scripts.candidate_workspace_qa.inline import (
    run_inline_cowork_qa,
)


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run live browser QA for the Candidate Workspace.")
    parser.add_argument(
        "--mode",
        choices=["inline-cowork", "cowork-brief"],
        default="inline-cowork",
        help=(
            "inline-cowork: current conversational Change Set and file-rail flow; "
            "cowork-brief: WS10 B4 brief render + blocking error."
        ),
    )
    parser.add_argument("--api-base-url", default=os.environ.get("AIW_API_BASE_URL", "http://127.0.0.1:8881"))
    parser.add_argument("--app-base-url", default=os.environ.get("AIW_APP_BASE_URL", "http://127.0.0.1:3024"))
    parser.add_argument("--tenant-id", default=os.environ.get("AIW_DEV_ORGANIZATION_ID", "org_aiw-demo"))
    parser.add_argument("--candidate-id", default=os.environ.get("AIW_DEV_CANDIDATE_USER_ID", "candidate_1"))
    parser.add_argument("--manifest-out", default="output/candidate_workspace_live_qa/live_qa_manifest.json")
    parser.add_argument("--screenshot-dir", default="output/candidate_workspace_live_qa/screens")
    parser.add_argument("--browser-session", default="cwliveqa")
    parser.add_argument("--browser", default=None)
    parser.add_argument("--headed", action="store_true")
    return parser


def main() -> int:
    parser = _build_arg_parser()
    args = parser.parse_args()

    try:
        if args.mode == "inline-cowork":
            manifest = run_inline_cowork_qa(args)
        else:
            manifest = run_cowork_brief_qa(args)
    except BrowserError as exc:
        print(f"candidate-workspace-live-qa: browser unavailable: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"candidate-workspace-live-qa: failed: {exc}", file=sys.stderr)
        return 1

    manifest_path = Path(args.manifest_out)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    if manifest["status"] != "passed":
        print(json.dumps(manifest, indent=2, sort_keys=True), file=sys.stderr)
        return 1
    print(f"candidate-workspace-live-qa: ok manifest={manifest_path}")
    return 0
