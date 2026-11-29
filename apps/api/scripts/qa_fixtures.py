#!/usr/bin/env python
"""Assign the QA seed bundles to the QA organization and seed the scenario library before readiness."""

from __future__ import annotations

from pathlib import Path
import sys

API_ROOT = Path(__file__).resolve().parents[1]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from scripts.generation_tooling import client_from_args
from scripts.qa_library_fixture import DEFAULT_FOLDER as LIBRARY_FOLDER, seed_library
from scripts.seed_bundles import operator_client, seed_bundle
from scripts.seed_qa_session import _parser, load_local_runtime_env, qa_manifest


GENERATOR_SMOKE_MANIFEST = (
    API_ROOT.parents[1] / "examples/assessments/mint-manifests/generator-smoke/manifest.yaml"
)
DECK_SMOKE_MANIFEST = (
    API_ROOT.parents[1] / "examples/assessments/mint-manifests/deck-smoke/manifest.yaml"
)


def main() -> int:
    load_local_runtime_env()
    args = _parser().parse_args()

    def progress(message: str) -> None:
        print(f"[qa-fixtures] {message}", flush=True)

    try:
        operator = operator_client(args.base_url)
        admin = client_from_args(args)
        for manifest_path in (qa_manifest(args).resolve(), GENERATOR_SMOKE_MANIFEST, DECK_SMOKE_MANIFEST):
            assigned = seed_bundle(operator, manifest_path, str(args.tenant_id), admin=admin)
            progress(f"Assigned {assigned['scenario_slug']}: family {assigned['task_family_id']}")
        library = seed_library(operator, folder=LIBRARY_FOLDER, count=3)
        progress(f"Scenario library fixtures: {', '.join(item['slug'] for item in library['scenarios'])}")
    except (KeyError, RuntimeError, ValueError) as exc:
        print(f"qa-fixtures failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
