#!/usr/bin/env python
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[3]


def release_gate_sha(release_sha: str, repo: Path = ROOT_DIR) -> dict[str, str]:
    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout

    release = git("rev-parse", "--verify", "--end-of-options", f"{release_sha}^{{commit}}").strip()
    # L598: a release merge can cancel its first parent's CI; its own plan covers that code.
    return {"gate_sha": release, "release_sha": release, "reason": "gate on release commit"}


def main() -> int:
    parser = argparse.ArgumentParser(description="Select the commit required to pass release CI.")
    parser.add_argument("--release-sha", required=True)
    parser.add_argument("--repo", type=Path, default=ROOT_DIR)
    args = parser.parse_args()
    try:
        result = release_gate_sha(args.release_sha, args.repo)
    except subprocess.CalledProcessError as exc:
        print(f"release gate failed: {exc.stderr.strip()}", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
