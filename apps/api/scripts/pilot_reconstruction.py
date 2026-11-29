from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.services.pilot_reconstruction import PilotReconstructionError, write_pilot_reconstruction


def main() -> int:
    parser = argparse.ArgumentParser(description="Build an operator-only offline pilot reconstruction")
    parser.add_argument("--raw-archive", type=Path, required=True)
    parser.add_argument("--derived-archive", type=Path, required=True)
    parser.add_argument("--html-output", type=Path, required=True)
    parser.add_argument("--completeness-output", type=Path, required=True)
    args = parser.parse_args()
    try:
        write_pilot_reconstruction(
            args.raw_archive, args.derived_archive, args.html_output, args.completeness_output
        )
    except PilotReconstructionError as exc:
        print(f"pilot reconstruction failed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
