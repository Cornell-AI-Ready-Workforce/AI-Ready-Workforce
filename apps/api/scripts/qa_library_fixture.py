"""Seed the QA stack scenario library for the headed scenario-library e2e.

Mints a platform-operator token and imports the generator-smoke bundle COUNT
times as "E2E library fixture A", "B", ... with the slugs generator-smoke,
e2e-library-fixture-b, ... Each import creates the library when it is missing,
then publishes the scenario and registers it for all organizations. The e2e
assigns A, edits B's registration and retires C. A rerun changes nothing.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import string
import sys
from typing import Any

SCRIPT_ROOT = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_ROOT.parents[2]
if str(SCRIPT_ROOT.parent) not in sys.path:
    sys.path.insert(0, str(SCRIPT_ROOT.parent))

from scripts.generation_tooling import PipelineClient
from scripts.seed_bundles import SeedEnvironment, import_seed, operator_client

DEFAULT_BASE_URL = "http://127.0.0.1:8881"
DEFAULT_FOLDER = REPO_ROOT / "examples/assessments/mint-manifests/generator-smoke"


def fixture_slug(letter: str) -> str:
    return "generator-smoke" if letter == "A" else f"e2e-library-fixture-{letter.lower()}"


def seed_library(client: PipelineClient, *, folder: Path, count: int) -> dict[str, Any]:
    environment = SeedEnvironment()
    scenarios = []
    for letter in string.ascii_uppercase[:count]:
        name = f"E2E library fixture {letter}"
        imported = import_seed(client, folder, slug=fixture_slug(letter), name=name, environment=environment)
        scenarios.append({"name": name, "scenario_id": imported["scenario_id"],
                          "slug": imported["slug"], "status": imported["status"]})
    return {"scenarios": scenarios}


def _count_arg(value: str) -> int:
    count = int(value)
    if not 1 <= count <= len(string.ascii_uppercase):
        raise argparse.ArgumentTypeError("count must be between 1 and 26")
    return count


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=os.getenv("AIW_API_BASE_URL", DEFAULT_BASE_URL))
    parser.add_argument(
        "--operator-email",
        help="Default: the first entry of AIW_PLATFORM_OPERATOR_EMAILS",
    )
    parser.add_argument("--folder", type=Path, default=DEFAULT_FOLDER, help="Scenario bundle folder")
    parser.add_argument("--count", type=_count_arg, default=3)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        client = operator_client(args.base_url, args.operator_email)
        result = seed_library(client, folder=args.folder.resolve(), count=args.count)
    except (RuntimeError, ValueError) as exc:
        print(f"qa-library-fixture failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
