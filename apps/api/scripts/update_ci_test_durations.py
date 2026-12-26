"""Rewrite ci_test_durations.json from the shard logs of one successful api-ci run.

Usage: uv run python apps/api/scripts/update_ci_test_durations.py RUN_ID
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

API_DIR = Path(__file__).resolve().parents[1]
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from scripts.pytest_shard import DURATIONS, LOG_MARKER

# Eleven backend and eight tenancy shards each print one record.
EXPECTED_RECORDS = 19


def merge_records(log: str) -> dict:
    records = [json.loads(line.split(LOG_MARKER, 1)[1]) for line in log.splitlines() if LOG_MARKER + "{" in line]
    if len(records) != EXPECTED_RECORDS:
        raise SystemExit(f"expected {EXPECTED_RECORDS} shard duration records, found {len(records)}")
    files: dict[str, float] = {}
    slow: dict[str, float] = {}
    for record in records:
        files.update(record["files"])
        slow.update(record["slow"])
    # A new test file weighs the same as the mean recorded file.
    default = sum(files.values()) / len(files)
    return {"default": round(default, 2), "files": dict(sorted(files.items())), "slow": dict(sorted(slow.items()))}


def main(run_id: str) -> None:
    def gh(*args: str) -> str:
        return subprocess.run(["gh", "run", "view", run_id, *args], check=True, capture_output=True, text=True).stdout

    conclusion = json.loads(gh("--json", "conclusion"))["conclusion"]
    if conclusion != "success":
        raise SystemExit(f"run {run_id} concluded {conclusion!r}; use a successful run")
    merged = merge_records(gh("--log"))
    DURATIONS.write_text(json.dumps(merged, indent=1) + "\n")
    print(f"{DURATIONS}: {len(merged['files'])} files, {len(merged['slow'])} slow cases, default {merged['default']}s")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(sys.argv[1])
